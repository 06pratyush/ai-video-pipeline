# The Windows installer's own pages. electron-builder finds this file by name and calls the
# custom* macros from its template (node_modules/app-builder-lib/templates/nsis).
#
# It is read before the wizard's libraries are, so everything here has to sit in a macro. It
# is also compiled twice, for the installer and the uninstaller, and any warning fails the
# build: hence the guard round variables that only the installer uses.

ManifestDPIAware true   # otherwise Windows enlarges the whole wizard as a blurry picture

!define /ifndef PYTHON_KEY "Software\Python\PythonCore"
!define /ifndef PYTHON_URL "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"
!define /ifndef PYTHON_SHA256 "5ee42c4eee1e6b4464bb23722f90b45303f79442df63083f05322f1785f5fdde"
!define DISK_NEEDED_GB 45

!ifndef BUILD_UNINSTALLER
  Var wantDesktop      # "1" or "0"
  Var choicesFor       # the install mode $wantDesktop was last read for
  Var wantPython
  Var pythonMissing
  Var desktopBox
  Var pythonBox
!endif

# ── Choices ───────────────────────────────────────────────────────────────────

# An upgrade must not bring back a shortcut somebody said no to, so the answer is kept. Read
# again when the install mode changes, as the two modes are separate installations.
!macro readChoices
  ${if} $choicesFor != $installMode
    StrCpy $choicesFor $installMode
    ReadRegStr $wantDesktop SHELL_CONTEXT "${INSTALL_REGISTRY_KEY}" DesktopShortcut
    ${if} $wantDesktop == ""
      StrCpy $wantDesktop "1"
    ${endIf}
  ${endIf}
!macroend

!macro customInit
  !insertmacro readChoices
  StrCpy $wantPython "0"   # a silent install downloads nothing
!macroend

# ── Python ────────────────────────────────────────────────────────────────────

!macro lookForPython ROOT VERSION
  ${if} $pythonMissing == "1"
    ReadRegStr $0 ${ROOT} "${PYTHON_KEY}\${VERSION}\InstallPath" "ExecutablePath"
    ${if} $0 != ""
    ${andIf} ${FileExists} "$0"
      StrCpy $pythonMissing "0"
    ${endIf}
  ${endIf}
!macroend

!macro pythonFunctions
  # The versions the speech engine supports; the same three as installer/bootstrap.py.
  Function findPython
    StrCpy $pythonMissing "1"
    !insertmacro lookForPython HKCU "3.11"
    !insertmacro lookForPython HKLM "3.11"
    !insertmacro lookForPython HKCU "3.12"
    !insertmacro lookForPython HKLM "3.12"
    !insertmacro lookForPython HKCU "3.10"
    !insertmacro lookForPython HKLM "3.10"
  FunctionEnd

  # Download Python and check it is the file we expect. Leaves "ok", or what went wrong, in $0.
  Function fetchPython
    inetc::get /POPUP "" /CAPTION "Downloading Python" "${PYTHON_URL}" "$PLUGINSDIR\python-setup.exe" /END
    Pop $0
    ${if} $0 != "OK"
      StrCpy $0 "The download did not finish ($0)."
      Return
    ${endIf}
    ${StdUtils.HashFile} $1 "SHA2-256" "$PLUGINSDIR\python-setup.exe"
    ${if} $1 != "${PYTHON_SHA256}"
      Delete "$PLUGINSDIR\python-setup.exe"
      StrCpy $0 "The downloaded file was not the one expected, so it was not opened."
      Return
    ${endIf}
    StrCpy $0 "ok"
  FunctionEnd

  # Leaves PATH and every other Python alone; the app looks where this puts it.
  Function installPython
    Call fetchPython
    ${if} $0 == "ok"
      StrCpy $1 "0"
      ${if} $installMode == "all"
        StrCpy $1 "1"
      ${endIf}
      ExecWait '"$PLUGINSDIR\python-setup.exe" /passive InstallAllUsers=$1 PrependPath=0 Include_test=0 Include_doc=0 Include_launcher=0 AssociateFiles=0 Shortcuts=0' $2
      Call findPython
      ${if} $pythonMissing == "0"
        Return
      ${endIf}
      StrCpy $0 "Its own installer stopped (code $2)."
    ${endIf}
    MessageBox MB_YESNO|MB_ICONEXCLAMATION "Python could not be installed. $0$\r$\n$\r$\nAI Video Studio is installed, but needs Python 3.11 before it can make videos.$\r$\n$\r$\nOpen the Python download page?" /SD IDNO IDNO done
    ExecShell "open" "https://www.python.org/downloads/release/python-3119/"
    done:
  FunctionEnd
!macroend

# ── Pages ─────────────────────────────────────────────────────────────────────

!macro customWelcomePage
  Function skipWelcome
    ${if} ${isUpdated}
    ${orIf} ${UAC_IsInnerInstance}   # "for everyone" restarts the wizard as administrator
      Abort
    ${endIf}
  FunctionEnd

  !define MUI_PAGE_CUSTOMFUNCTION_PRE skipWelcome
  !define MUI_WELCOMEPAGE_TITLE "Welcome to AI Video Studio"
  !define MUI_WELCOMEPAGE_TEXT "Turn a script into a narrated video, made entirely on your own computer. No account, no subscription, and nothing is uploaded.$\r$\n$\r$\nFor the best results you need an NVIDIA graphics card with at least 8 GB of memory.$\r$\n$\r$\nClick Next to continue."
  !insertmacro MUI_PAGE_WELCOME
!macroend

!macro optionsPage
  Function showOptions
    ${if} ${isUpdated}
      Abort
    ${endIf}
    !insertmacro readChoices
    Call findPython

    !insertmacro MUI_HEADER_TEXT "Choose Options" "Pick what Setup should add."
    nsDialogs::Create 1018
    Pop $0
    ${if} $0 == error
      Abort
    ${endIf}

    ${NSD_CreateCheckbox} 0 2u 100% 12u "Create a &desktop shortcut"
    Pop $desktopBox
    ${NSD_SetState} $desktopBox $wantDesktop

    StrCpy $pythonBox ""
    StrCpy $4 24   # how far down the page the note goes
    ${if} $pythonMissing == "1"
      ${NSD_CreateCheckbox} 0 22u 100% 12u "Install &Python 3.11 (about 25 MB)"
      Pop $pythonBox
      ${NSD_Check} $pythonBox
      ${NSD_CreateLabel} 12u 36u 280u 18u "AI Video Studio needs it, and it was not found on this computer. It comes from python.org and leaves your other programs alone."
      Pop $0
      StrCpy $4 66
    ${endIf}

    # Not $LOCALAPPDATA, which means the shared folder when installing for everyone.
    ReadEnvStr $1 LOCALAPPDATA
    ${NSD_CreateLabel} 0 $4u 100% 28u "The first time you open it, AI Video Studio downloads its AI models, about 27 GB, to:$\r$\n$1\ai-video-studio"
    Pop $0

    ${GetRoot} "$1" $2
    ${DriveSpace} "$2\" "/D=F /S=G" $3
    ${if} $3 < ${DISK_NEEDED_GB}
      IntOp $4 $4 + 32
      ${NSD_CreateLabel} 0 $4u 100% 20u "Drive $2 has $3 GB free. Please make room for about ${DISK_NEEDED_GB} GB before opening AI Video Studio."
      Pop $0
      SetCtlColors $0 0xC2353B transparent
    ${endIf}

    nsDialogs::Show
  FunctionEnd

  Function keepOptions
    ${NSD_GetState} $desktopBox $wantDesktop
    StrCpy $wantPython "0"
    ${if} $pythonBox != ""
      ${NSD_GetState} $pythonBox $wantPython
    ${endIf}
  FunctionEnd

  Page custom showOptions keepOptions
!macroend

!macro customPageAfterChangeDir
  !insertmacro pythonFunctions
  !insertmacro optionsPage

  # For the last page, which the template adds.
  !define MUI_FINISHPAGE_TITLE "AI Video Studio is installed"
  !define MUI_FINISHPAGE_TEXT "The first time you open it, it sets itself up and downloads its AI models. That is about 27 GB, so it can take a while.$\r$\n$\r$\nClick Finish to close Setup."
  !define MUI_FINISHPAGE_RUN_TEXT "Open AI Video Studio"
!macroend

# ── Install and uninstall ─────────────────────────────────────────────────────

!macro customInstall
  WriteRegStr SHELL_CONTEXT "${INSTALL_REGISTRY_KEY}" DesktopShortcut $wantDesktop
  ${if} $wantDesktop == "0"
    # The template has just made one; it has no setting for asking first.
    WinShell::UninstShortcut "$newDesktopLink"
    Delete "$newDesktopLink"
  ${endIf}
  ${if} $wantPython == "1"
    Call installPython
  ${endIf}
!macroend

!macro customUnInstall
  ${ifNot} ${isUpdated}
    ReadEnvStr $0 LOCALAPPDATA
    StrCpy $0 "$0\ai-video-studio\studio\app\runtime"
    ${if} ${FileExists} "$0\*.*"
      MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Delete the downloaded AI models too?$\r$\n$\r$\nThis frees tens of gigabytes, but they download again if you reinstall. Your videos, projects and settings are kept either way." /SD IDNO IDNO keepModels
      RMDir /r "$0"
      keepModels:
    ${endIf}
  ${endIf}
!macroend
