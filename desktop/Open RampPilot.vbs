Option Explicit
Dim files, shell, root, marker, version, pattern, release, python
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = files.GetParentFolderName(WScript.ScriptFullName)
Set marker = files.OpenTextFile(files.BuildPath(root, "current.txt"), 1)
version = Trim(marker.ReadAll)
marker.Close
Set pattern = New RegExp
pattern.Pattern = "^\d+\.\d+\.\d+(-beta\.\d+)?$"
If Not pattern.Test(version) Then
    MsgBox "RampPilot could not find its installed version. Run the RampPilot installer to repair it.", 16, "RampPilot"
    WScript.Quit 1
End If
release = files.BuildPath(files.BuildPath(root, "versions"), version)
python = files.BuildPath(release, "runtime\pythonw.exe")
shell.CurrentDirectory = release
shell.Run """" & python & """ -m desktop.runtime", 0, False
