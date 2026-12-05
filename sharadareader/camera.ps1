# camera.ps1 - list the cameras and take a photo with the camera system of Windows
# (Windows.Media.Capture, the same that the Windows Camera app uses). No extra program is needed.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File camera.ps1 -List
#            one camera per line: <device id> TAB <name> TAB <front|back|> TAB <True|False enabled>
#        powershell ... -File camera.ps1 -Out <photo.jpg> [-Device <device id>] [-Settle <milliseconds>]
#                       [-MaxWidth <pixels>]
#            takes one photo at the camera's highest resolution (or the highest up to MaxWidth: a quick
#            test photo for checking the position of the page); prints OK
# Exit codes: 0 done, 2 no camera, 3 access to the camera is turned off in Windows, 4 the camera is busy
# or could not start, 5 the photo could not be saved, 1 other errors (the message is on the last line).
param([switch]$List, [string]$Device = "", [string]$Out = "", [int]$Settle = 1500, [int]$MaxWidth = 0)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Devices.Enumeration.DeviceInformation, Windows.Devices.Enumeration, ContentType = WindowsRuntime]
$null = [Windows.Media.Capture.MediaCapture, Windows.Media.Capture, ContentType = WindowsRuntime]
$null = [Windows.Media.MediaProperties.ImageEncodingProperties, Windows.Media.MediaProperties, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFolder, Windows.Storage, ContentType = WindowsRuntime]

$methods = [System.WindowsRuntimeSystemExtensions].GetMethods()
$asTaskOperation = $methods | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$asTaskAction = $methods | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1

function Await($op, [Type]$type) {
    $task = $asTaskOperation.MakeGenericMethod($type).Invoke($null, @($op))
    $null = $task.Wait(-1)
    return $task.Result
}
function AwaitAction($op) {
    $task = $asTaskAction.Invoke($null, @($op))
    $null = $task.Wait(-1)
}
function Fail([int]$code, [string]$message) {
    [Console]::Out.WriteLine("ERROR`t$message")
    exit $code
}
function Inner($err) {
    $e = $err.Exception
    while ($e.InnerException) { $e = $e.InnerException }
    return $e
}

$cameras = Await ([Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync(
    [Windows.Devices.Enumeration.DeviceClass]::VideoCapture)) ([Windows.Devices.Enumeration.DeviceInformationCollection])

if ($List) {
    foreach ($c in $cameras) {
        $panel = ""
        if ($c.EnclosureLocation) {
            $p = [string]$c.EnclosureLocation.Panel
            if ($p -eq "Front") { $panel = "front" } elseif ($p -eq "Back") { $panel = "back" }
        }
        "$($c.Id)`t$($c.Name)`t$panel`t$($c.IsEnabled)"
    }
    exit 0
}

if (-not $Out) { Fail 1 "No file name for the photo." }
if ($cameras.Count -eq 0) { Fail 2 "No camera was found." }
if ($Device -and -not ($cameras | Where-Object { $_.Id -eq $Device })) {
    Fail 2 "The chosen camera is not connected."
}

$settings = New-Object Windows.Media.Capture.MediaCaptureInitializationSettings
$settings.StreamingCaptureMode = [Windows.Media.Capture.StreamingCaptureMode]::Video
if ($Device) { $settings.VideoDeviceId = $Device }
$capture = New-Object Windows.Media.Capture.MediaCapture
try {
    AwaitAction ($capture.InitializeAsync($settings))
} catch {
    $e = Inner $_
    if ($e -is [System.UnauthorizedAccessException] -or $e.HResult -eq -2147024891) {
        Fail 3 "Windows does not let programs use the camera."
    }
    Fail 4 "The camera could not be started. It may be in use by another program. ($($e.Message))"
}

# The highest resolution: of the photo stream, else of the video stream that photos are taken from
$controller = $capture.VideoDeviceController
foreach ($kind in @([Windows.Media.Capture.MediaStreamType]::Photo, [Windows.Media.Capture.MediaStreamType]::VideoRecord)) {
    try {
        $best = $controller.GetAvailableMediaStreamProperties($kind) |
            Where-Object { $_.Width -and $_.Height -and ($MaxWidth -le 0 -or $_.Width -le $MaxWidth) } |
            Sort-Object -Property @{ Expression = { [int64]$_.Width * [int64]$_.Height } } -Descending |
            Select-Object -First 1
        if ($best) { AwaitAction ($controller.SetMediaStreamPropertiesAsync($kind, $best)) }
    } catch { }
}

$full = [System.IO.Path]::GetFullPath($Out)
$folderPath = [System.IO.Path]::GetDirectoryName($full)
$name = [System.IO.Path]::GetFileName($full)
try {
    $folder = Await ([Windows.Storage.StorageFolder]::GetFolderFromPathAsync($folderPath)) ([Windows.Storage.StorageFolder])
    $jpeg = [Windows.Media.MediaProperties.ImageEncodingProperties]::CreateJpeg()
    if ($Settle -gt 0) {
        # a first photo lets the camera set its brightness and focus; it is thrown away
        $warm = Await ($folder.CreateFileAsync("warmup-$name", [Windows.Storage.CreationCollisionOption]::ReplaceExisting)) ([Windows.Storage.StorageFile])
        try { AwaitAction ($capture.CapturePhotoToStorageFileAsync($jpeg, $warm)) } catch { }
        try { if ($controller.FocusControl.Supported) { AwaitAction ($controller.FocusControl.FocusAsync()) } } catch { }
        Start-Sleep -Milliseconds $Settle
        try { AwaitAction ($warm.DeleteAsync()) } catch { }
    }
    $file = Await ($folder.CreateFileAsync($name, [Windows.Storage.CreationCollisionOption]::ReplaceExisting)) ([Windows.Storage.StorageFile])
    AwaitAction ($capture.CapturePhotoToStorageFileAsync($jpeg, $file))
} catch {
    $e = Inner $_
    Fail 5 "The photo could not be taken or saved. ($($e.Message))"
} finally {
    $capture.Dispose()
}
"OK`t$full"
exit 0
