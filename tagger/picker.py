"""Native Windows folder picker (Explorer-style IFileOpenDialog), invoked from WSL via PowerShell."""
import base64
import os
import shutil
import subprocess

# C# wrapper around the Vista+ IFileOpenDialog in folder mode. A hidden TopMost form owns the
# dialog so it appears in front of the browser instead of behind it.
_PS = r'''
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @"
using System; using System.Runtime.InteropServices; using System.Windows.Forms;
public static class Picker {
  [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")] class FileOpenDialog {}
  [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IFileDialog {
    [PreserveSig] int Show(IntPtr owner); void SetFileTypes(); void SetFileTypeIndex(); void GetFileTypeIndex();
    void Advise(); void Unadvise(); void SetOptions(uint fos); void GetOptions(out uint fos);
    void SetDefaultFolder(IShellItem si); void SetFolder(IShellItem si); void GetFolder(); void GetCurrentSelection();
    void SetFileName(); void GetFileName(); void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string t);
    void SetOkButtonLabel(); void SetFileNameLabel(); void GetResult(out IShellItem si);
  }
  [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IShellItem { void BindToHandler(); void GetParent(); void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name); }
  [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
  static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, [MarshalAs(UnmanagedType.LPStruct)] Guid riid, out IShellItem item);
  public static string Pick(string initial) {
    var d = (IFileDialog)new FileOpenDialog();
    d.SetOptions(0x20 | 0x40);  // FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM
    d.SetTitle("Elegir carpeta con audio");
    if (!String.IsNullOrEmpty(initial)) {
      try { IShellItem si; SHCreateItemFromParsingName(initial, IntPtr.Zero, typeof(IShellItem).GUID, out si); d.SetFolder(si); } catch {}
    }
    using (var owner = new Form { TopMost = true, ShowInTaskbar = false, Opacity = 0, StartPosition = FormStartPosition.CenterScreen }) {
      owner.Show(); owner.Activate();
      int hr = d.Show(owner.Handle);
      if (hr == unchecked((int)0x800704C7)) return "";  // ERROR_CANCELLED: user closed the dialog
      Marshal.ThrowExceptionForHR(hr);
    }
    IShellItem r; d.GetResult(out r); string p; r.GetDisplayName(0x80058000, out p); return p;  // SIGDN_FILESYSPATH
  }
}
"@
[Picker]::Pick($env:TAGGER_INITIAL)
'''


class PickerUnavailable(Exception):
    pass


def _wslpath(flag: str, path: str) -> str:
    return subprocess.run(["wslpath", flag, path], capture_output=True, text=True, check=True).stdout.strip()


def _env(win_initial: str) -> dict:
    # Keep the WSL interop variables; WSLENV forwards TAGGER_INITIAL to the Windows process.
    env = dict(os.environ, TAGGER_INITIAL=win_initial)
    env["WSLENV"] = ":".join(filter(None, [env.get("WSLENV"), "TAGGER_INITIAL"]))
    return env


def pick_folder(initial: str = "") -> str | None:
    """Open the Windows folder dialog; returns the chosen folder as a WSL path, or None if cancelled."""
    ps = shutil.which("powershell.exe")
    if not ps or not shutil.which("wslpath"):
        raise PickerUnavailable("El selector de carpetas solo está disponible en WSL con Windows.")
    win_initial = ""
    if initial:
        try:
            win_initial = _wslpath("-w", initial)
        except subprocess.CalledProcessError:
            pass
    encoded = base64.b64encode(_PS.encode("utf-16-le")).decode()
    r = subprocess.run([ps, "-NoProfile", "-STA", "-NonInteractive", "-EncodedCommand", encoded],
                       capture_output=True, env=_env(win_initial), timeout=600)
    if r.returncode != 0:
        raise PickerUnavailable(f"No se pudo abrir el selector: {r.stderr.decode('utf-8', 'replace')[-300:]}")
    chosen = r.stdout.decode("utf-8-sig", "replace").strip()
    return _wslpath("-u", chosen) if chosen else None
