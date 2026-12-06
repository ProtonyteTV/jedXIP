# setup.py
# Windows Explorer integration for jedXIP (file type, double-click, right-click menus).
#
# Usage:
#   python setup.py install                  for the current user (no administrator needed)
#   python setup.py install --all-users      for every user (run as Administrator)
#   python setup.py install --exe "C:\path\jedXIP.exe"   use a specific program
#   python setup.py install --default-all    also make jedXIP the default for .zip .rar .7z .tar.gz ... (see below)
#   python setup.py uninstall [--all-users]
#
# After "install" you get:
#   * double-click on .jed / .xip / .xar opens jedXIP
#   * every other supported format (.zip .rar .7z .tar .gz .bz2 .xz .zst ...) appears in "Open with" -> jedXIP,
#     without taking the file type away from the program you use now (add --default-all to make jedXIP the default;
#     Windows 10/11 may still ask you to confirm that in Settings > Default apps)
#   * right-click an archive:       "Extract here with jedXIP"
#   * right-click a file / folder:  "Add to jedXIP archive"  (creates <name>.xip next to it)

import os
import sys

try:
    import winreg
except ImportError:  # not Windows
    winreg = None

from jedXIP_logic import APP_VERSION, OPEN_EXTS

PROG_ID = "jedXIP.Archive"
EXTENSIONS = (".jed", ".xip", ".xar")                                  # jedXIP's own: always the default program
OTHER_EXTENSIONS = tuple(e for e in OPEN_EXTS if e not in EXTENSIONS)  # everything else it can open
COMPRESS_KEYS = (r"*\shell\jedXIP.Compress", r"Directory\shell\jedXIP.Compress")


def find_command_base():
    """Returns (program_to_run, extra_args, icon). Prefers a built jedXIP.exe, falls back to pythonw + jedXIP.py."""
    here = os.path.dirname(os.path.abspath(__file__))
    if "--exe" in sys.argv:
        i = sys.argv.index("--exe")
        if i + 1 >= len(sys.argv):
            raise FileNotFoundError('--exe needs a path, for example: --exe "C:\\path\\jedXIP.exe"')
        exe = sys.argv[i + 1]
        if not os.path.isfile(exe):
            raise FileNotFoundError(f"The program was not found: {exe}")
        return os.path.abspath(exe), "", os.path.abspath(exe)
    for candidate in (os.path.join(here, "jedXIP.exe"), os.path.join(here, "dist", "jedXIP.exe")):
        if os.path.isfile(candidate):
            return candidate, "", candidate
    script = os.path.join(here, "jedXIP.py")
    if not os.path.isfile(script):
        raise FileNotFoundError(f"Neither jedXIP.exe nor jedXIP.py was found in {here}")
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")  # no console window
    if not os.path.isfile(pythonw):
        pythonw = sys.executable
    ico = os.path.join(here, "jedXIP.ico")
    return pythonw, f'"{script}"', ico if os.path.isfile(ico) else pythonw


def root_key(all_users):
    """Per-user keys need no administrator rights; they behave the same as the machine-wide ones."""
    return (winreg.HKEY_LOCAL_MACHINE if all_users else winreg.HKEY_CURRENT_USER), r"Software\Classes"


def set_default(hive, path, value):
    with winreg.CreateKey(hive, path) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)


def set_value(hive, path, name, value):
    with winreg.CreateKey(hive, path) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def notify_shell():
    """Tells Explorer to refresh icons and file types right away."""
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED
    except Exception:
        pass


def delete_tree(hive, path):
    """Deletes a registry key together with everything below it."""
    try:
        with winreg.OpenKey(hive, path, 0, winreg.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    child = winreg.EnumKey(key, 0)
                except OSError:
                    break
                delete_tree(hive, path + "\\" + child)
        winreg.DeleteKey(hive, path)
        return True
    except FileNotFoundError:
        return False


def install(all_users):
    print(f"Installing jedXIP {APP_VERSION} Explorer integration ({'all users' if all_users else 'current user'})...")
    program, extra, icon = find_command_base()
    base = f'"{program}"' + (f" {extra}" if extra else "")
    hive, root = root_key(all_users)

    set_default(hive, rf"{root}\{PROG_ID}", "jedXIP Archive")
    set_default(hive, rf"{root}\{PROG_ID}\DefaultIcon", f'"{icon}",0')
    set_default(hive, rf"{root}\{PROG_ID}\shell", "open")
    set_default(hive, rf"{root}\{PROG_ID}\shell\open", "Open with jedXIP")
    set_default(hive, rf"{root}\{PROG_ID}\shell\open\command", f'{base} "%1"')
    set_default(hive, rf"{root}\{PROG_ID}\shell\extracthere", "Extract here with jedXIP")
    set_default(hive, rf"{root}\{PROG_ID}\shell\extracthere\command", f'{base} --extract-here "%1"')
    default_all = "--default-all" in sys.argv
    for ext in EXTENSIONS + (OTHER_EXTENSIONS if default_all else ()):
        set_default(hive, rf"{root}\{ext}", PROG_ID)
    if not default_all:  # offer jedXIP in "Open with" without replacing the current program
        for ext in OTHER_EXTENSIONS:
            with winreg.CreateKey(hive, rf"{root}\{ext}\OpenWithProgids") as key:
                winreg.SetValueEx(key, PROG_ID, 0, winreg.REG_NONE, b"")

    for key_path in COMPRESS_KEYS:
        full = rf"{root}\{key_path}"
        set_default(hive, full, "Add to jedXIP archive")
        set_value(hive, full, "Icon", f'"{icon}",0')
        set_value(hive, full, "MultiSelectModel", "Single")  # Explorer would start one window per selected item
        set_default(hive, rf"{full}\command", f'{base} --compress "%1"')

    notify_shell()
    print("\nSUCCESS: jedXIP is now connected to Windows Explorer.")
    print("  - Double-click a .jed, .xip or .xar file to open it")
    print("  - " + ("jedXIP is the default for all supported archive types" if default_all else
                    'zip, rar, 7z, tar, gz ... are offered under "Open with" -> jedXIP'))
    print('  - Right-click an archive for "Extract here with jedXIP"')
    print('  - Right-click a file or folder for "Add to jedXIP archive"')
    if sys.getwindowsversion().build >= 22000:
        print('  (Windows 11: the entries are under "Show more options" or Shift + right-click.)')


def uninstall(all_users):
    print("Removing jedXIP Explorer integration...")
    hive, root = root_key(all_users)
    removed = False
    for ext in EXTENSIONS + OTHER_EXTENSIONS:
        path = rf"{root}\{ext}"
        try:  # only remove the file type if it still points to jedXIP (never someone else's setting)
            with winreg.OpenKey(hive, path) as key:
                value, _ = winreg.QueryValueEx(key, "")
            if value == PROG_ID:
                if ext in EXTENSIONS:
                    removed |= delete_tree(hive, path)
                else:  # .zip, .rar ...: the key may hold other settings, so only take jedXIP out of it
                    with winreg.OpenKey(hive, path, 0, winreg.KEY_SET_VALUE) as key:
                        winreg.DeleteValue(key, "")
                    removed = True
                print(f"  - Removed {ext}")
            else:
                print(f"  - Left {ext} alone (it belongs to another program)")
        except FileNotFoundError:
            pass
        try:  # the "Open with" entry
            with winreg.OpenKey(hive, rf"{path}\OpenWithProgids", 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, PROG_ID)
            removed = True
        except (FileNotFoundError, OSError):
            pass
    for path in [rf"{root}\{PROG_ID}"] + [rf"{root}\{k}" for k in COMPRESS_KEYS]:
        if delete_tree(hive, path):
            removed = True
            print(f"  - Removed {path.replace(root + chr(92), '')}")
    notify_shell()
    print("\nSUCCESS: jedXIP integration removed." if removed else "\nNothing to remove.")


def main():
    if winreg is None:
        print("This tool only works on Windows.")
        return 1
    skip = sys.argv.index("--exe") + 1 if "--exe" in sys.argv else -1  # the path after --exe is not a command
    args = [a for i, a in enumerate(sys.argv) if i > 0 and i != skip and not a.startswith("--")]
    all_users = "--all-users" in sys.argv
    if not args or args[0] not in ("install", "uninstall"):
        print("Usage: python setup.py [install|uninstall] [--all-users] [--exe path]")
        return 1
    try:
        (install if args[0] == "install" else uninstall)(all_users)
    except FileNotFoundError as e:
        print(f"\nERROR: {e}")
        return 1
    except PermissionError:
        print("\nERROR: Permission denied.")
        if all_users:
            print("Run the command prompt 'As Administrator', or leave out --all-users.")
        return 1
    except OSError as e:
        print(f"\nAn unexpected error occurred: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())