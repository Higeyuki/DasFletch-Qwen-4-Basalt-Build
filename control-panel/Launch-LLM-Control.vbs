Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
dashPath = fso.BuildPath(scriptDir, "dashboard.py")

' Prefer pythonw on PATH; fall back to Hermes Desktop's bundled Python if present.
pythonw = "pythonw.exe"
localAppData = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%")
hermesTools = fso.BuildPath(localAppData, "hermes\tools")
If fso.FolderExists(hermesTools) Then
    For Each subf In fso.GetFolder(hermesTools).SubFolders
        candidate = fso.BuildPath(subf.Path, "pythonw.exe")
        If fso.FileExists(candidate) Then
            pythonw = candidate
            Exit For
        End If
    Next
End If

shell.Run """" & pythonw & """ """ & dashPath & """", 0, False
