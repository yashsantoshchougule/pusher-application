Option Explicit
Dim fso, shell, rootDir, nodeCmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
rootDir = fso.GetParentFolderName(fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName)))
shell.CurrentDirectory = rootDir
nodeCmd = "node ""frontend\scripts\dev-full.mjs"" --local --app --wait-window --log"
shell.Run nodeCmd, 0, False
