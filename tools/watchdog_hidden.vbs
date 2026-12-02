' LAFhvst watchdog hidden launcher.
' wscript(GUI 서브시스템)는 콘솔 창을 만들지 않으므로 5분 주기 와치독이
' 게임 포커스를 훔치는 0.1초 깜빡임이 발생하지 않는다.
' 스크립트 자기 위치 기준으로 경로를 유도한다(폴더 이동 대응).

Dim fso, sh, root, ps1
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
ps1 = root & "\tools\server_autostart.ps1"

Set sh = CreateObject("WScript.Shell")
sh.Run "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & ps1 & """", 0, False
