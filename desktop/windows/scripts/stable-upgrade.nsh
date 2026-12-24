; Only this bridge installer is restricted to upgrading 1.0.0. Later installers
; must be able to upgrade the registered 1.0.1, including to a signed build.
!if "${VERSION}" == "1.0.1"
; Check before electron-builder runs the old uninstaller, including in silent mode.
!macro checkStableSlot ROOT KEY
  ReadRegStr $0 ${ROOT} "${KEY}" "DisplayVersion"
  ReadRegStr $1 ${ROOT} "${KEY}" "UninstallString"
  ${If} $0 != ""
  ${OrIf} $1 != ""
    ${If} $0 != "1.0.0"
      MessageBox MB_OK|MB_ICONSTOP "This installer only upgrades Omi 1.0.0." /SD IDOK
      SetErrorLevel 1638
      Quit
    ${EndIf}
  ${EndIf}
!macroend

!macro customInit
  Push $0
  Push $1
  !insertmacro checkStableSlot HKCU "${UNINSTALL_REGISTRY_KEY}"
  !insertmacro checkStableSlot HKLM "${UNINSTALL_REGISTRY_KEY}"
  !ifdef UNINSTALL_REGISTRY_KEY_2
    !insertmacro checkStableSlot HKCU "${UNINSTALL_REGISTRY_KEY_2}"
    !insertmacro checkStableSlot HKLM "${UNINSTALL_REGISTRY_KEY_2}"
  !endif
  Pop $1
  Pop $0
!macroend
!endif
