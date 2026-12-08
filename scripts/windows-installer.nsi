; 文件职责：按当前 Windows 用户安装桌面程序，管理快捷方式、更新和卸载。
Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"
!include "${PAYLOAD_MANIFEST}"

!ifndef PRODUCT_NAME
  !define PRODUCT_NAME "FlameSense"
!endif
!define PRODUCT_KEY "Software\${PRODUCT_NAME}"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${PRODUCT_NAME}"

Name "${PRODUCT_NAME} ${APP_VERSION}"
OutFile "${OUTPUT_FILE}"
InstallDir "$LOCALAPPDATA\Programs\${PRODUCT_NAME}"
InstallDirRegKey HKCU "${PRODUCT_KEY}" "InstallLocation"
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "${PRODUCT_NAME}"
VIAddVersionKey /LANG=2052 "FileDescription" "${PRODUCT_NAME} Windows 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${APP_VERSION}"

!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\app\FlameSense.exe"
!define MUI_FINISHPAGE_RUN_TEXT "打开 FlameSense"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "此安装包需要 64 位 Windows。" /SD IDOK
    SetErrorLevel 2
    Quit
  ${EndIf}
  SetRegView 64
  SetShellVarContext current
FunctionEnd

Function un.onInit
  SetRegView 64
  SetShellVarContext current
FunctionEnd

; 独占打开入口以检查程序是否运行。检查失败时不改动已安装文件。
!macro CheckExecutableIdle
  ${If} ${FileExists} "$INSTDIR\app\FlameSense.exe"
    System::Call 'kernel32::CreateFileW(w "$INSTDIR\app\FlameSense.exe", i 0x40000000, i 0, p 0, i 3, i 0, p 0)p.r0'
    ${If} $0 == -1
      MessageBox MB_ICONSTOP "无法更新或移除程序文件。请关闭 FlameSense 后重试。" /SD IDOK
      SetErrorLevel 3
      Quit
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p r0)'
  ${EndIf}
!macroend

Section "程序文件"
  ; 保留由用户放入安装根目录的其他文件。仅管理带标记的 app 目录和安装器自己的路径。
  ReadRegStr $1 HKCU "${PRODUCT_KEY}" "InstallLocation"
  ${If} $1 != ""
  ${AndIf} $1 != $INSTDIR
    MessageBox MB_ICONSTOP "当前用户已有安装。请使用原安装目录覆盖更新。" /SD IDOK
    SetErrorLevel 2
    Quit
  ${EndIf}
  ; 上次发布被中断时，先恢复可识别的旧版本。未知残留保留到恢复目录，不递归删除。
  ${IfNot} ${FileExists} "$INSTDIR\app"
  ${AndIf} ${FileExists} "$INSTDIR\.previous\.flamesense-package"
    ClearErrors
    Rename "$INSTDIR\.previous" "$INSTDIR\app"
    IfErrors recovery_failed
  ${EndIf}
  System::Call 'kernel32::GetTickCount()i.r3'
  ${If} ${FileExists} "$INSTDIR\.incoming"
    ClearErrors
    Rename "$INSTDIR\.incoming" "$INSTDIR\recovery-incoming-$3"
    IfErrors recovery_failed
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\.previous"
    ClearErrors
    Rename "$INSTDIR\.previous" "$INSTDIR\recovery-previous-$3"
    IfErrors recovery_failed
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\app"
  ${OrIf} ${FileExists} "$INSTDIR\Uninstall.exe"
    ${IfNot} ${FileExists} "$INSTDIR\app\.flamesense-package"
      MessageBox MB_ICONSTOP "选定目录中已有同名文件。请选择其他目录。" /SD IDOK
      SetErrorLevel 2
      Quit
    ${EndIf}
  ${EndIf}
  !insertmacro CheckExecutableIdle

  ; 先解压新版本，再切换目录。发布失败时恢复旧版本。
  ClearErrors
  SetOutPath "$INSTDIR\.incoming"
  File /r "${PAYLOAD_DIR}\*"
  IfErrors install_failed
  WriteUninstaller "$INSTDIR\.incoming\Uninstall.exe"
  IfErrors install_failed
  SetOutPath "$INSTDIR"
  ${If} ${FileExists} "$INSTDIR\app\.flamesense-package"
    Rename "$INSTDIR\app" "$INSTDIR\.previous"
    IfErrors install_failed
  ${EndIf}
  Rename "$INSTDIR\.incoming" "$INSTDIR\app"
  IfErrors publish_failed

  ; 只删除本包有明确清单的文件。旧版本独有的文件或用户文件保留在 .previous。
  ${If} ${FileExists} "$INSTDIR\.previous\.flamesense-package"
    !insertmacro RemovePayload "$INSTDIR\.previous"
    Delete "$INSTDIR\.previous\Uninstall.exe"
    RMDir "$INSTDIR\.previous"
    ${If} ${FileExists} "$INSTDIR\.previous"
      System::Call 'kernel32::GetTickCount()i.r3'
      ; RMDir 因保留用户文件而失败是预期情况，不能把旧错误标志带入 Rename。
      ClearErrors
      Rename "$INSTDIR\.previous" "$INSTDIR\retained-previous-$3"
      IfErrors recovery_failed
    ${EndIf}
  ${EndIf}
  CreateShortcut "$SMPROGRAMS\${PRODUCT_NAME}.lnk" "$INSTDIR\app\FlameSense.exe"
  WriteRegStr HKCU "${PRODUCT_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "${PRODUCT_NAME}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\app\FlameSense.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '$\"$INSTDIR\app\Uninstall.exe$\"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '$\"$INSTDIR\app\Uninstall.exe$\" /S'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  Goto installed

  recovery_failed:
    MessageBox MB_ICONSTOP "无法保留上次安装文件。请关闭 FlameSense，并检查安装目录权限后重试。" /SD IDOK
    SetErrorLevel 1
    Quit

  publish_failed:
    ClearErrors
    Rename "$INSTDIR\.previous" "$INSTDIR\app"
  install_failed:
    SetOutPath "$TEMP"
    !insertmacro RemovePayload "$INSTDIR\.incoming"
    Delete "$INSTDIR\.incoming\Uninstall.exe"
    RMDir "$INSTDIR\.incoming"
    MessageBox MB_ICONSTOP "安装未完成。请检查安装目录是否可写，并关闭正在运行的 FlameSense。" /SD IDOK
    SetErrorLevel 1
    Quit
  installed:
SectionEnd

Section "Uninstall"
  ; 卸载器位于 app 内。只删除已安装清单，项目目录与 AppData 均不在删除范围内。
  ${IfNot} ${FileExists} "$INSTDIR\.flamesense-package"
    SetErrorLevel 2
    Quit
  ${EndIf}
  StrCpy $2 "$INSTDIR"
  ${GetParent} "$INSTDIR" $INSTDIR
  !insertmacro CheckExecutableIdle
  SetOutPath "$TEMP"
  !insertmacro RemovePayload "$2"
  Delete "$2\Uninstall.exe"
  RMDir "$2"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}.lnk"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  DeleteRegKey HKCU "${PRODUCT_KEY}"
  RMDir "$INSTDIR"
SectionEnd
