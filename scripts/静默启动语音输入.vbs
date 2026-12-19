Option Explicit
Dim shell, fso, scriptDir, folder, program
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
folder = fso.GetParentFolderName(scriptDir)
program = fso.BuildPath(folder, ".venv\Scripts\pythonw.exe")
If Not fso.FileExists(program) Then WScript.Quit 1
shell.CurrentDirectory = folder
shell.Run """" & program & """ """ & fso.BuildPath(folder, "app.py") & """", 0, False
