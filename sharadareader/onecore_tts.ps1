# onecore_tts.ps1 - speak text into WAV files with the Windows OneCore voices
# (Windows.Media.SpeechSynthesis: the voices of Narrator, Windows 10 and later).
# Used by Sharada Reader for "Save as audio" and DAISY books.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File onecore_tts.ps1 -ListVoices
#       one line a voice: <voice id> TAB <language tag> TAB <name>
#   powershell ... -File onecore_tts.ps1 [-Rate 1.0] [-Volume 1.0] [-Pitch 1.0]
#       prints "ready", then reads one job a line from standard input, as JSON (ASCII, \u escapes):
#       {"text": "...", "path": "C:\\...\\p1.wav", "voice": "<voice id or empty>"}
#       and answers each with "ok" or "error <message>". Ends when standard input is closed.
param([switch]$ListVoices, [double]$Rate = 1.0, [double]$Volume = 1.0, [double]$Pitch = 1.0)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]

$asTaskGeneric = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1

function Await($op, [Type]$type) {
    $task = $asTaskGeneric.MakeGenericMethod($type).Invoke($null, @($op))
    $null = $task.Wait(-1)
    return $task.Result
}

$all = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices

if ($ListVoices) {
    foreach ($v in $all) { "$($v.Id)`t$($v.Language)`t$($v.DisplayName)" }
    exit 0
}

$synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
try {
    # Windows 10 1803 and later; older Windows speak at the normal rate and volume
    $synth.Options.SpeakingRate = [Math]::Max(0.5, [Math]::Min(6.0, $Rate))
    $synth.Options.AudioVolume = [Math]::Max(0.0, [Math]::Min(1.0, $Volume))
    $synth.Options.AudioPitch = [Math]::Max(0.0, [Math]::Min(2.0, $Pitch))
} catch { }

$current = ""
[Console]::Out.WriteLine("ready")
[Console]::Out.Flush()
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if (-not $line.Trim()) { continue }
    try {
        $job = $line | ConvertFrom-Json
        if ($job.voice -and $job.voice -ne $current) {
            $v = $all | Where-Object { $_.Id -eq $job.voice } | Select-Object -First 1
            if ($v) { $synth.Voice = $v; $current = $job.voice }
        }
        $stream = Await ($synth.SynthesizeTextToStreamAsync([string]$job.text)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
        $size = [uint32]$stream.Size
        $reader = New-Object Windows.Storage.Streams.DataReader($stream.GetInputStreamAt(0))
        $null = Await ($reader.LoadAsync($size)) ([uint32])
        $bytes = New-Object byte[] $size
        $reader.ReadBytes($bytes)
        [System.IO.File]::WriteAllBytes([string]$job.path, $bytes)
        $reader.Dispose()
        $stream.Dispose()
        [Console]::Out.WriteLine("ok")
    } catch {
        [Console]::Out.WriteLine("error " + ($_.Exception.Message -replace "[`r`n]+", " "))
    }
    [Console]::Out.Flush()
}
