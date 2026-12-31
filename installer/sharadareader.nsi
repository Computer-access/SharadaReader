; ======================================================================
;  Sharada Reader - NSIS installer script
;  Built by installer.cmd:  makensis /DVERSION=<APP_VERSION of config.py> installer\sharadareader.nsi
;  Installs for all users in C:\Program Files\Sharada Reader (administrator rights),
;  or for the current user only in %LOCALAPPDATA%\Programs\Sharada Reader (no rights
;  needed). Silent: setup.exe /S [/AllUsers | /CurrentUser] [/D=folder]
; ======================================================================
Unicode true
SetCompressor /SOLID lzma
SetCompressorDictSize 64
ManifestDPIAware true

!ifndef VERSION
  !define VERSION "4.0.0"
!endif
!define APP      "Sharada Reader"
!define EXE      "SharadaReader.exe"
!define ROOT     ".."
!define DIST     "${ROOT}\dist\SharadaReader"
!define DATA     "${ROOT}\data"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\SharadaReader"
!define CLASSES  "Software\Classes"

!define MULTIUSER_EXECUTIONLEVEL Highest
!define MULTIUSER_MUI
!define MULTIUSER_INSTALLMODE_COMMANDLINE
!define MULTIUSER_USE_PROGRAMFILES64
!define MULTIUSER_INSTALLMODE_INSTDIR "Sharada Reader"
!define MULTIUSER_INSTALLMODE_INSTDIR_REGISTRY_KEY "Software\SharadaReader"
!define MULTIUSER_INSTALLMODE_INSTDIR_REGISTRY_VALUENAME "InstallDir"
!define MULTIUSER_INSTALLMODE_DEFAULT_REGISTRY_KEY "Software\SharadaReader"
!define MULTIUSER_INSTALLMODE_DEFAULT_REGISTRY_VALUENAME "InstallMode"
!include "MUI2.nsh"
!include "MultiUser.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

Name "${APP} ${VERSION}"
OutFile "${ROOT}\dist\SharadaReader-${VERSION}-setup.exe"
ShowInstDetails show
ShowUninstDetails show
BrandingText "${APP} ${VERSION}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "FileDescription" "${APP} setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "${APP}"

!define MUI_ICON   "sharadareader.ico"
!define MUI_UNICON "sharadareader.ico"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_SMALLDESC
!define MUI_WELCOMEPAGE_TEXT "This installs ${APP} ${VERSION}, an accessible reader for PDF, Word, RTF, text and scanned books, with OCR for Indian languages and braille (BRF).$\r$\n$\r$\nInstall it for all users (in Program Files) or only for you. The OCR engine and languages are downloaded later, only when you need them.$\r$\n$\r$\nClose ${APP} if it is running, then press Next."
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Start ${APP}"
!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR\docs\user_manual.html"
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Open the user manual"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${ROOT}\LICENSE"
!insertmacro MULTIUSER_PAGE_INSTALLMODE
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; ---------------------------------------------------------------------------
!macro CHECK_NOT_RUNNING exe id
  ; a running program cannot be replaced or deleted
  ${If} ${FileExists} "${exe}"
    retry_${id}:
    ClearErrors
    Rename "${exe}" "${exe}.check"
    ${If} ${Errors}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Close ${APP} (or its older version), then press Retry." /SD IDCANCEL IDRETRY retry_${id}
      Abort "${APP} is running."
    ${EndIf}
    Rename "${exe}.check" "${exe}"
  ${EndIf}
!macroend

Function .onInit
  SetRegView 64                ; a 64-bit program: no WOW6432Node keys
  !insertmacro MULTIUSER_INIT
FunctionEnd

Function un.onInit
  SetRegView 64
  !insertmacro MULTIUSER_UNINIT
FunctionEnd

; Odu Reader 1.0 and Pathaka 1.1-1.2 are the old names of Sharada Reader: keep their downloaded
; OCR engine, languages and training data, then remove the old program
!macro REMOVE_OLD root key exe id
  ReadRegStr $0 ${root} "Software\Microsoft\Windows\CurrentVersion\Uninstall\${key}" "InstallLocation"
  ${If} $0 != ""
  ${AndIf} $0 != $INSTDIR
  ${AndIf} ${FileExists} "$0\uninstall.exe"
    !insertmacro CHECK_NOT_RUNNING "$0\${exe}" ${id}
    DetailPrint "Replacing the older version in $0 (settings and OCR languages are kept)"
    CreateDirectory "$INSTDIR\data"
    !insertmacro MOVE_DATA "tessdata"
    !insertmacro MOVE_DATA "Tesseract-OCR"
    !insertmacro MOVE_DATA "training"
    ExecWait '"$0\uninstall.exe" /S _?=$0'
    Delete "$0\uninstall.exe"
    RMDir "$0\data"
    RMDir "$0"
  ${EndIf}
!macroend

!macro MOVE_DATA name
  ${If} ${FileExists} "$0\data\${name}\*.*"
  ${AndIfNot} ${FileExists} "$INSTDIR\data\${name}\*.*"
    Rename "$0\data\${name}" "$INSTDIR\data\${name}"
  ${EndIf}
!macroend

Function RemoveOldVersions
  !insertmacro REMOVE_OLD HKCU "OduReader" "OduReader.exe" odu
  !insertmacro REMOVE_OLD HKCU "Pathaka" "Pathaka.exe" pathaka_user
  ${If} $MultiUser.InstallMode == "AllUsers"         ; only an administrator can remove these
    !insertmacro REMOVE_OLD HKLM "Pathaka" "Pathaka.exe" pathaka_all
  ${EndIf}
FunctionEnd

; Right-click menu of File Explorer: "Convert with Sharada Reader" and a submenu of formats.
; On Windows 11 it is under "Show more options" (Shift+F10 or the Applications key).
!define CONVERT_MENU "SharadaReader.ConvertMenu"
!macro CONVERT_TO key label
  WriteRegStr SHCTX "${CLASSES}\${CONVERT_MENU}\shell\${key}" "MUIVerb" "${label}"
  WriteRegStr SHCTX "${CLASSES}\${CONVERT_MENU}\shell\${key}\command" "" '"$INSTDIR\${EXE}" --convert-to ${key} "%1"'
!macroend
!macro CONVERT_FROM ext
  WriteRegStr SHCTX "${CLASSES}\SystemFileAssociations\${ext}\shell\SharadaReader.Convert" "MUIVerb" "Convert with ${APP}"
  WriteRegStr SHCTX "${CLASSES}\SystemFileAssociations\${ext}\shell\SharadaReader.Convert" "Icon" "$INSTDIR\${EXE},0"
  WriteRegStr SHCTX "${CLASSES}\SystemFileAssociations\${ext}\shell\SharadaReader.Convert" "ExtendedSubCommandsKey" "${CONVERT_MENU}"
!macroend
!macro UN_CONVERT_FROM ext
  DeleteRegKey SHCTX "${CLASSES}\SystemFileAssociations\${ext}\shell\SharadaReader.Convert"
!macroend
!macro CONVERT_EXTENSIONS do
  !insertmacro ${do} ".docx"
  !insertmacro ${do} ".odt"
  !insertmacro ${do} ".rtf"
  !insertmacro ${do} ".txt"
  !insertmacro ${do} ".md"
  !insertmacro ${do} ".markdown"
  !insertmacro ${do} ".html"
  !insertmacro ${do} ".htm"
  !insertmacro ${do} ".tex"
  !insertmacro ${do} ".latex"
  !insertmacro ${do} ".epub"
  !insertmacro ${do} ".rst"
  !insertmacro ${do} ".org"
  !insertmacro ${do} ".typ"
  !insertmacro ${do} ".pdf"
!macroend

Section "${APP} (required)" SecApp
  SectionIn RO
  !insertmacro CHECK_NOT_RUNNING "$INSTDIR\${EXE}" inst
  Call RemoveOldVersions
  SetOutPath "$INSTDIR"
  ; remove the program files of an older version (settings and downloaded languages stay)
  RMDir /r "$INSTDIR\_internal"
  RMDir /r "$INSTDIR\pandoc"                   ; put back by its section when chosen
  !insertmacro CONVERT_EXTENSIONS UN_CONVERT_FROM   ; the same for the right-click menu
  DeleteRegKey SHCTX "${CLASSES}\${CONVERT_MENU}"
  File "${DIST}\${EXE}"
  File /r "${DIST}\_internal"
  SetOutPath "$INSTDIR\docs"
  File "${ROOT}\docs\user_manual.html"
  SetOutPath "$INSTDIR\lib"
  File "${ROOT}\lib\README.txt"
  File /nonfatal "${ROOT}\lib\nvdaControllerClient64.dll"
  SetOutPath "$INSTDIR\samples"
  File "${ROOT}\samples\sample.txt"
  File "${ROOT}\samples\sample.pdf"
  File "${ROOT}\samples\sample_indic.pdf"
  SetOutPath "$INSTDIR"
  File "/oname=README.md" "${ROOT}\README.md"
  File "/oname=LICENSE.txt" "${ROOT}\LICENSE"

  ; Start menu
  CreateDirectory "$SMPROGRAMS\${APP}"
  CreateShortCut "$SMPROGRAMS\${APP}\${APP}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0
  CreateShortCut "$SMPROGRAMS\${APP}\${APP} user manual.lnk" "$INSTDIR\docs\user_manual.html"
  CreateShortCut "$SMPROGRAMS\${APP}\Uninstall ${APP}.lnk" "$INSTDIR\uninstall.exe"

  ; "Open with" for supported documents (does not change the default program)
  WriteRegStr SHCTX "${CLASSES}\Applications\${EXE}" "FriendlyAppName" "${APP}"
  WriteRegStr SHCTX "${CLASSES}\Applications\${EXE}\shell\open\command" "" '"$INSTDIR\${EXE}" "%1"'
  WriteRegStr SHCTX "${CLASSES}\SharadaReader.Document" "" "Document (${APP})"
  WriteRegStr SHCTX "${CLASSES}\SharadaReader.Document\DefaultIcon" "" "$INSTDIR\${EXE},0"
  WriteRegStr SHCTX "${CLASSES}\SharadaReader.Document\shell\open\command" "" '"$INSTDIR\${EXE}" "%1"'
  !macro OPEN_WITH ext
    WriteRegStr SHCTX "${CLASSES}\Applications\${EXE}\SupportedTypes" "${ext}" ""
    WriteRegStr SHCTX "${CLASSES}\${ext}\OpenWithProgids" "SharadaReader.Document" ""
  !macroend
  !insertmacro OPEN_WITH ".pdf"
  !insertmacro OPEN_WITH ".docx"
  !insertmacro OPEN_WITH ".rtf"
  !insertmacro OPEN_WITH ".txt"
  !insertmacro OPEN_WITH ".md"
  !insertmacro OPEN_WITH ".html"
  !insertmacro OPEN_WITH ".htm"
  !insertmacro OPEN_WITH ".png"
  !insertmacro OPEN_WITH ".jpg"
  !insertmacro OPEN_WITH ".tif"
  !insertmacro OPEN_WITH ".tiff"
  !insertmacro OPEN_WITH ".jpeg"
  !insertmacro OPEN_WITH ".bmp"
  !insertmacro OPEN_WITH ".gif"
  !insertmacro OPEN_WITH ".webp"
  !insertmacro OPEN_WITH ".avif"
  WriteRegStr SHCTX "Software\Microsoft\Windows\CurrentVersion\App Paths\${EXE}" "" "$INSTDIR\${EXE}"

  ; Programs and Features
  WriteRegStr SHCTX "Software\SharadaReader" "InstallDir" "$INSTDIR"
  WriteRegStr SHCTX "Software\SharadaReader" "InstallMode" "$MultiUser.InstallMode"
  WriteRegStr SHCTX "${UNINST_KEY}" "DisplayName" "${APP}"
  WriteRegStr SHCTX "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr SHCTX "${UNINST_KEY}" "Publisher" "${APP}"
  WriteRegStr SHCTX "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\${EXE},0"
  WriteRegStr SHCTX "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr SHCTX "${UNINST_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr SHCTX "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD SHCTX "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD SHCTX "${UNINST_KEY}" "NoRepair" 1
  WriteUninstaller "$INSTDIR\uninstall.exe"
SectionEnd

!if /FileExists "${DATA}\liblouis\liblouis.dll"
Section "Braille translator (liblouis)" SecBraille
  SectionIn RO
  SetOutPath "$INSTDIR\data\liblouis"
  RMDir /r "$INSTDIR\data\liblouis\tables"
  File "${DATA}\liblouis\liblouis.dll"
  File /nonfatal "${DATA}\liblouis\VERSION.txt"
  File "/oname=README.txt" "liblouis-README.txt"
  SetOutPath "$INSTDIR\data\liblouis\tables"
  File /r "${DATA}\liblouis\tables\*.*"
SectionEnd
!endif

!if /FileExists "${DATA}\pandoc\pandoc.exe"
Section "Pandoc (convert files)" SecPandoc
  SetOutPath "$INSTDIR\pandoc"
  File "${DATA}\pandoc\pandoc.exe"
  File /nonfatal "${DATA}\pandoc\COPYRIGHT.txt"
  File /nonfatal "${DATA}\pandoc\COPYING.rtf"
SectionEnd
!endif

Section "Convert files from the right-click menu" SecConvert
  !insertmacro CONVERT_TO "docx" "To Word document (.docx)"
  !insertmacro CONVERT_TO "txt" "To plain text (.txt)"
  !insertmacro CONVERT_TO "rtf" "To Rich Text Format (.rtf)"
  !insertmacro CONVERT_TO "html" "To web page (.html)"
  !insertmacro CONVERT_TO "md" "To Markdown (.md)"
  !insertmacro CONVERT_TO "odt" "To OpenDocument text (.odt)"
  !insertmacro CONVERT_TO "tex" "To LaTeX (.tex)"
  !insertmacro CONVERT_TO "epub" "To EPUB e-book (.epub)"
  WriteRegStr SHCTX "${CLASSES}\${CONVERT_MENU}\shell\zchoose" "MUIVerb" "Choose the format and options..."
  WriteRegDWORD SHCTX "${CLASSES}\${CONVERT_MENU}\shell\zchoose" "CommandFlags" 0x20
  WriteRegStr SHCTX "${CLASSES}\${CONVERT_MENU}\shell\zchoose\command" "" '"$INSTDIR\${EXE}" --convert "%1"'
  !insertmacro CONVERT_EXTENSIONS CONVERT_FROM
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
SectionEnd

Section "Desktop shortcut (Ctrl+Alt+P)" SecDesktop
  CreateShortCut "$DESKTOP\${APP}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0 SW_SHOWNORMAL CONTROL|ALT|P "${APP} - accessible document reader"
SectionEnd

Section "-size"
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD SHCTX "${UNINST_KEY}" "EstimatedSize" "$0"
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecApp} "The reader, the user manual and sample files."
  !if /FileExists "${DATA}\liblouis\liblouis.dll"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecBraille} "Save documents as braille (BRF): Bharati braille for Indian languages and Unified English Braille."
  !endif
  !if /FileExists "${DATA}\pandoc\pandoc.exe"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecPandoc} "Pandoc (pandoc.org, GPL), the program that converts files from one format into another. Without it, ${APP} offers to download pandoc when you first convert a file."
  !endif
  !insertmacro MUI_DESCRIPTION_TEXT ${SecConvert} "Convert with ${APP} in the right-click menu of Word, text, RTF, LaTeX, HTML, Markdown, EPUB and PDF files: to Word, text, RTF, HTML and more."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "A desktop icon. Ctrl+Alt+P starts ${APP} from anywhere."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

; ---------------------------------------------------------------------------
Section "Uninstall"
  !insertmacro CHECK_NOT_RUNNING "$INSTDIR\${EXE}" un
  Delete "$DESKTOP\${APP}.lnk"
  RMDir /r "$SMPROGRAMS\${APP}"

  ; only what the installer or Sharada Reader put there (never the whole chosen folder)
  Delete "$INSTDIR\${EXE}"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\LICENSE.txt"
  RMDir /r "$INSTDIR\_internal"
  RMDir /r "$INSTDIR\docs"
  RMDir /r "$INSTDIR\lib"
  RMDir /r "$INSTDIR\samples"
  RMDir /r "$INSTDIR\data\Tesseract-OCR"
  RMDir /r "$INSTDIR\data\tessdata"
  RMDir /r "$INSTDIR\data\liblouis"
  RMDir /r "$INSTDIR\data\pandoc"
  RMDir /r "$INSTDIR\pandoc"
  RMDir "$INSTDIR\data"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"

  DeleteRegKey SHCTX "${CLASSES}\Applications\${EXE}"
  DeleteRegKey SHCTX "${CLASSES}\SharadaReader.Document"
  DeleteRegKey HKCU "${CLASSES}\Applications\${EXE}"
  DeleteRegKey HKCU "${CLASSES}\SharadaReader.Document"
  !macro UN_OPEN_WITH ext
    DeleteRegValue SHCTX "${CLASSES}\${ext}\OpenWithProgids" "SharadaReader.Document"
    DeleteRegValue HKCU "${CLASSES}\${ext}\OpenWithProgids" "SharadaReader.Document"   ; written by Preferences, File types
  !macroend
  !insertmacro UN_OPEN_WITH ".pdf"
  !insertmacro UN_OPEN_WITH ".docx"
  !insertmacro UN_OPEN_WITH ".rtf"
  !insertmacro UN_OPEN_WITH ".txt"
  !insertmacro UN_OPEN_WITH ".md"
  !insertmacro UN_OPEN_WITH ".html"
  !insertmacro UN_OPEN_WITH ".htm"
  !insertmacro UN_OPEN_WITH ".png"
  !insertmacro UN_OPEN_WITH ".jpg"
  !insertmacro UN_OPEN_WITH ".tif"
  !insertmacro UN_OPEN_WITH ".tiff"
  !insertmacro UN_OPEN_WITH ".jpeg"
  !insertmacro UN_OPEN_WITH ".bmp"
  !insertmacro UN_OPEN_WITH ".gif"
  !insertmacro UN_OPEN_WITH ".webp"
  !insertmacro UN_OPEN_WITH ".avif"
  !insertmacro CONVERT_EXTENSIONS UN_CONVERT_FROM
  DeleteRegKey SHCTX "${CLASSES}\${CONVERT_MENU}"
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
  DeleteRegKey SHCTX "Software\Microsoft\Windows\CurrentVersion\App Paths\${EXE}"
  DeleteRegKey SHCTX "${UNINST_KEY}"
  DeleteRegKey SHCTX "Software\SharadaReader"

  MessageBox MB_YESNO|MB_ICONQUESTION "Also delete your ${APP} settings, bookmarks and logs?" /SD IDNO IDNO keep
    RMDir /r "$APPDATA\SharadaReader"
  keep:
SectionEnd
