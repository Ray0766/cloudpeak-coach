; The installer of the desktop app, CloudpeakCoach-Setup.exe: NSIS 3 (Unicode), built by tools/build_app.py, which
; passes the defines below on makensis's command line. Per user, no administrator: the program goes to
; %LOCALAPPDATA%\Programs\CloudpeakCoach, a shortcut to the Start menu and (a checkbox on the last page, or /DESKTOP
; with /S) one to the desktop, the entry in Settings > Apps to HKCU. The app's own data (%LOCALAPPDATA%\CloudpeakCoach:
; config.yaml, the recorded games and logs, the downloaded data and icons) is never written here; the uninstaller
; asks whether to remove it too (no, when run silently with /S; yes without asking with /REMOVEDATA).
;
; Defines (all from build_app.py): VERSION (0.1.0), VERSION4 (0.1.0.0), SRCDIR (the app folder), OUTFILE, ICON,
; LICENSE (the GPL text shown), FILES (an .nsh of the uninstaller's Delete / RMDir lines for every top-level entry of
; SRCDIR), SIZE_KB (Settings > Apps' size); optional SIGN (a command that signs "%1": the installer and the uninstaller).

Unicode true
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!include "FileFunc.nsh"

!define APP_NAME "云巅教练"
!define APP_ID "CloudpeakCoach"
!define EXE "CloudpeakCoach.exe"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}"
!define SOURCE_URL "https://github.com/Ray0766/cloudpeak-coach"

Name "${APP_NAME}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APP_ID}"
BrandingText "${APP_NAME} ${VERSION}"
ShowInstDetails nevershow
ShowUninstDetails nevershow

VIProductVersion "${VERSION4}"
VIFileVersion "${VERSION4}"
VIAddVersionKey /LANG=2052 "ProductName" "${APP_NAME}"
VIAddVersionKey /LANG=2052 "FileDescription" "${APP_NAME} 安装程序"
VIAddVersionKey /LANG=2052 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "GPL-3.0-or-later; ${SOURCE_URL}"

!ifdef SIGN
  !finalize '${SIGN}'
  !uninstfinalize '${SIGN}'
!endif

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_ABORTWARNING
!define MUI_LICENSEPAGE_TEXT_TOP "云巅教练是自由软件，按 GNU 通用公共许可证第 3 版或更新版本发布。"
!define MUI_LICENSEPAGE_TEXT_BOTTOM "用它不需要接受任何协议：许可证给你使用、修改和再分发的权利。源代码：${SOURCE_URL}"
!define MUI_LICENSEPAGE_BUTTON "$(^NextBtn)"
!insertmacro MUI_PAGE_LICENSE "${LICENSE}"
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "现在打开云巅教练"
!define MUI_FINISHPAGE_SHOWREADME ""
!define MUI_FINISHPAGE_SHOWREADME_TEXT "在桌面放一个快捷方式"
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION DesktopShortcut
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"

Function DesktopShortcut
  CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0
FunctionEnd

Section "Install"
  SetShellVarContext current
  ; an app already running (an update over it) is asked to end: it holds its files open
  IfFileExists "$INSTDIR\${EXE}" 0 +2
    ExecWait '"$INSTDIR\${EXE}" --quit'
  ; the previous version's program files go first (none of the user's data is in this folder)
  !include "${FILES}"
  SetOutPath "$INSTDIR"
  File /r "${SRCDIR}\*.*"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/DESKTOP" $R1
  IfErrors +2
    Call DesktopShortcut
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "cloudpeak-coach"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "URLInfoAbout" "${SOURCE_URL}"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "EstimatedSize" ${SIZE_KB}
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  ExecWait '"$INSTDIR\${EXE}" --quit'
  Delete "$SMPROGRAMS\${APP_NAME}.lnk"
  Delete "$DESKTOP\${APP_NAME}.lnk"
  !include "${FILES}"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINST_KEY}"
  ; the data too: asked (/S answers no), or without asking with /REMOVEDATA
  ${un.GetParameters} $R0
  ClearErrors
  ${un.GetOptions} $R0 "/REMOVEDATA" $R1
  IfErrors ask
    RMDir /r "$LOCALAPPDATA\${APP_ID}"
    Goto done
  ask:
  MessageBox MB_YESNO|MB_ICONQUESTION "要不要同时删除云巅教练的数据？$\r$\n$\r$\n$LOCALAPPDATA\${APP_ID}$\r$\n$\r$\n里面是你的设置（config.yaml）、录下的对局和日志、下载的赛季数据和图标、置顶的阵容。选「否」会留着它，以后重新安装接着用。" /SD IDNO IDNO done
    RMDir /r "$LOCALAPPDATA\${APP_ID}"
  done:
SectionEnd
