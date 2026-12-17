#include <windows.h>
#include <wchar.h>

int WINAPI wWinMain(HINSTANCE instance,HINSTANCE previous,PWSTR args,int show) {
    wchar_t path[32768], python[32768], cmd[] = L"pythonw.exe -B -m unicalisator.desktop";
    if (!GetModuleFileNameW(NULL,path,32768)) return 1;
    *wcsrchr(path,L'\\')=0;
    if(wcslen(path)>32700) return 1;
    wcscat(path,L"\\runtime");
    wcscpy(python,path);
    wcscat(python,L"\\pythonw.exe");
    STARTUPINFOW si={sizeof(si)};
    PROCESS_INFORMATION pi={0};
    if (!CreateProcessW(python,cmd,NULL,NULL,FALSE,CREATE_NO_WINDOW,NULL,path,&si,&pi)) {
        MessageBoxW(NULL,L"Cannot start AIWA Uniquifier. Extract the entire ZIP first.",L"AIWA Uniquifier",MB_ICONERROR);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
