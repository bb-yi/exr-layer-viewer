#include <windows.h>
#include <wchar.h>


static BOOL find_pythonw(wchar_t *path, DWORD capacity)
{
  const wchar_t *key = L"Software\\Python\\PythonCore\\3.13\\InstallPath";
  const HKEY roots[] = {HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE};
  for (size_t index = 0; index < sizeof(roots) / sizeof(roots[0]); index++) {
    DWORD bytes = capacity * sizeof(*path);
    if (RegGetValueW(roots[index], key, L"WindowedExecutablePath",
                     RRF_RT_REG_SZ | RRF_RT_REG_EXPAND_SZ, NULL, path, &bytes) == ERROR_SUCCESS) {
      DWORD attributes = GetFileAttributesW(path);
      if (attributes != INVALID_FILE_ATTRIBUTES && !(attributes & FILE_ATTRIBUTE_DIRECTORY)) {
        return TRUE;
      }
    }
  }
  return FALSE;
}


int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR arguments, int show_command)
{
  (void)instance;
  (void)previous;
  (void)show_command;

  wchar_t directory[MAX_PATH];
  DWORD length = GetModuleFileNameW(NULL, directory, MAX_PATH);
  if (length == 0 || length >= MAX_PATH) {
    MessageBoxW(NULL, L"Could not locate the EXR viewer directory.", L"EXR Layer Viewer", MB_ICONERROR);
    return 1;
  }

  wchar_t *separator = wcsrchr(directory, L'\\');
  if (separator == NULL) {
    MessageBoxW(NULL, L"Could not locate app.pyw.", L"EXR Layer Viewer", MB_ICONERROR);
    return 1;
  }
  *separator = L'\0';

  wchar_t executable[MAX_PATH];
  BOOL direct = find_pythonw(executable, MAX_PATH);
  if (!direct) {
    DWORD windows_length = GetSystemWindowsDirectoryW(executable, MAX_PATH);
    const wchar_t launcher[] = L"\\pyw.exe";
    if (windows_length == 0 || windows_length + sizeof(launcher) / sizeof(*launcher) > MAX_PATH) {
      MessageBoxW(NULL, L"Could not locate the Python launcher.", L"EXR Layer Viewer", MB_ICONERROR);
      return 1;
    }
    wcscat(executable, launcher);
  }
  wchar_t command[32768];
  int written = _snwprintf(
      command,
      sizeof(command) / sizeof(command[0]),
      L"\"%ls\"%ls \"%ls\\app.pyw\" %ls",
      executable,
      direct ? L"" : L" -3.13",
      directory,
      arguments != NULL ? arguments : L"");
  if (written < 0 || written >= (int)(sizeof(command) / sizeof(command[0]))) {
    MessageBoxW(NULL, L"The launch command is too long.", L"EXR Layer Viewer", MB_ICONERROR);
    return 1;
  }

  STARTUPINFOW startup = {0};
  PROCESS_INFORMATION process = {0};
  startup.cb = sizeof(startup);
  if (!CreateProcessW(
          executable,
          command,
          NULL,
          NULL,
          FALSE,
          CREATE_UNICODE_ENVIRONMENT,
          NULL,
          directory,
          &startup,
          &process))
  {
    MessageBoxW(
        NULL,
        L"Python 3.13 could not start. Run launch_exr_viewer.bat for dependency details.",
        L"EXR Layer Viewer",
        MB_ICONERROR);
    return 1;
  }

  AllowSetForegroundWindow(process.dwProcessId);
  CloseHandle(process.hThread);
  CloseHandle(process.hProcess);
  return 0;
}
