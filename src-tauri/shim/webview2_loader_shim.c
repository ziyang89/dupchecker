/*
 * WebView2Loader 的静态转发壳（只在 GNU 工具链下使用）
 * ----------------------------------------------------------------------------
 * Tauri 依赖的 webview2-com-sys 在 MSVC 工具链下静态链接 WebView2LoaderStatic.lib；
 * 在 MinGW（x86_64-pc-windows-gnu）下它却会动态链接 WebView2Loader.dll，
 * 结果 exe 单独拷走就报「找不到 WebView2Loader.dll」打不开。
 *
 * 这个壳把 WebView2Loader.dll 的字节编进 exe（loader_dll.inc 由 build.rs 生成），
 * 第一次调用时把它释放到 %LOCALAPPDATA%\DupChecker\WebView2Loader.dll（不可写时退到
 * %TEMP%），再用 LoadLibraryW 加载并转发两个导出函数。
 * 这样 GNU 工具链也能产出真正的单文件 exe。
 */
#include <windows.h>

#include "loader_dll.inc"

typedef HRESULT(WINAPI* CreateEnvFn)(PCWSTR, PCWSTR, void*, void*);
typedef HRESULT(WINAPI* GetVerFn)(PCWSTR, LPWSTR*);

static HMODULE g_loader = NULL;
static INIT_ONCE g_once = INIT_ONCE_STATIC_INIT;

static BOOL write_dll(const wchar_t* path) {
    WIN32_FILE_ATTRIBUTE_DATA fad;
    if (GetFileAttributesExW(path, GetFileExInfoStandard, &fad) &&
        fad.nFileSizeHigh == 0 && fad.nFileSizeLow == kLoaderDllSize) {
        return TRUE; // 已经释放过，大小也对
    }
    wchar_t tmp[MAX_PATH * 2];
    lstrcpynW(tmp, path, MAX_PATH * 2 - 8);
    lstrcatW(tmp, L".tmp");
    HANDLE h = CreateFileW(tmp, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) {
        return FALSE;
    }
    DWORD written = 0;
    BOOL ok = WriteFile(h, kLoaderDll, kLoaderDllSize, &written, NULL);
    CloseHandle(h);
    if (!ok || written != kLoaderDllSize) {
        DeleteFileW(tmp);
        return FALSE;
    }
    if (!MoveFileExW(tmp, path, MOVEFILE_REPLACE_EXISTING)) {
        // 可能另一个实例正好也在写：文件已经在目标位置且大小对就当作成功
        DeleteFileW(tmp);
        if (!GetFileAttributesExW(path, GetFileExInfoStandard, &fad) ||
            fad.nFileSizeHigh != 0 || fad.nFileSizeLow != kLoaderDllSize) {
            return FALSE;
        }
    }
    return TRUE;
}

static BOOL CALLBACK init_loader(PINIT_ONCE once, PVOID param, PVOID* ctx) {
    (void)once;
    (void)param;
    (void)ctx;
    wchar_t dir[MAX_PATH];
    wchar_t path[MAX_PATH * 2];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", dir, MAX_PATH);
    if (n > 0 && n < MAX_PATH - 16) {
        lstrcatW(dir, L"\\DupChecker");
        CreateDirectoryW(dir, NULL);
        lstrcpynW(path, dir, MAX_PATH * 2 - 32);
        lstrcatW(path, L"\\WebView2Loader.dll");
        if (write_dll(path)) {
            g_loader = LoadLibraryW(path);
        }
    }
    if (!g_loader) {
        n = GetEnvironmentVariableW(L"TEMP", dir, MAX_PATH);
        if (n > 0 && n < MAX_PATH - 48) {
            lstrcpynW(path, dir, MAX_PATH * 2 - 32);
            lstrcatW(path, L"\\DupChecker-WebView2Loader.dll");
            if (write_dll(path)) {
                g_loader = LoadLibraryW(path);
            }
        }
    }
    if (!g_loader) {
        // 最后兜底：exe 旁边或 PATH 里如果有，就直接用
        g_loader = LoadLibraryW(L"WebView2Loader.dll");
    }
    return TRUE;
}

static FARPROC get_proc(const char* name) {
    InitOnceExecuteOnce(&g_once, init_loader, NULL, NULL);
    return g_loader ? GetProcAddress(g_loader, name) : NULL;
}

HRESULT WINAPI CreateCoreWebView2EnvironmentWithOptions(
    PCWSTR browserExecutableFolder, PCWSTR userDataFolder,
    void* environmentOptions, void* environmentCreatedHandler) {
    CreateEnvFn fn = (CreateEnvFn)get_proc("CreateCoreWebView2EnvironmentWithOptions");
    if (!fn) {
        return (HRESULT)0x80004005L; // E_FAIL
    }
    return fn(browserExecutableFolder, userDataFolder,
              environmentOptions, environmentCreatedHandler);
}

HRESULT WINAPI GetAvailableCoreWebView2BrowserVersionString(
    PCWSTR browserExecutableFolder, LPWSTR* versionInfo) {
    GetVerFn fn = (GetVerFn)get_proc("GetAvailableCoreWebView2BrowserVersionString");
    if (!fn) {
        return (HRESULT)0x80004005L;
    }
    return fn(browserExecutableFolder, versionInfo);
}
