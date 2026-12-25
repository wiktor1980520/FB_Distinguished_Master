// 王牌分发客户端精简启动器。
// 只负责定位共享运行环境、首次补齐程序脚本，然后通过运行环境启动程序。
// 后续程序更新只下载 app zip（几百 KB），不用重新下载整个运行环境。
package main

import (
	"archive/zip"
	"bytes"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

// 由 -ldflags "-X main.buildRole=publish" 注入；为空时按 exe 文件名识别。
var buildRole = ""

const defaultBaseURL = "https://wp.1024byte.net"

var (
	user32       = syscall.NewLazyDLL("user32.dll")
	procMsgBoxW  = user32.NewProc("MessageBoxW")
	kernel32     = syscall.NewLazyDLL("kernel32.dll")
	procSetDll   = kernel32.NewProc("SetDllDirectoryW")
)

func messageBox(title, text string, flags uintptr) {
	t, err1 := syscall.UTF16PtrFromString(title)
	m, err2 := syscall.UTF16PtrFromString(text)
	if err1 != nil || err2 != nil {
		return
	}
	procMsgBoxW.Call(0, uintptr(unsafe.Pointer(m)), uintptr(unsafe.Pointer(t)), flags)
}

func detectRole() string {
	if buildRole == "publish" || buildRole == "pull" {
		return buildRole
	}
	name := strings.ToLower(filepath.Base(os.Args[0]))
	if strings.Contains(name, "pull") {
		return "pull"
	}
	return "publish"
}

func baseURL() string {
	if v := strings.TrimSpace(os.Getenv("WANGPAI_BASE_URL")); v != "" {
		return strings.TrimRight(v, "/")
	}
	return defaultBaseURL
}

func exePath() string {
	p, err := os.Executable()
	if err != nil {
		return os.Args[0]
	}
	if r, err := filepath.EvalSymlinks(p); err == nil {
		p = r
	}
	if abs, err := filepath.Abs(p); err == nil {
		p = abs
	}
	return p
}

func ensureAppScript(appDir, role, base string) (string, error) {
	target := filepath.Join(appDir, ".state", "app", role, "wangpai_client.py")
	if fi, err := os.Stat(target); err == nil && !fi.IsDir() && fi.Size() > 50*1024 {
		return target, nil
	}
	url := fmt.Sprintf("%s/download/thin/fastdrama-%s-app.zip?t=%d", base, role, time.Now().Unix())
	client := &http.Client{Timeout: 60 * time.Second}
	resp, err := client.Get(url)
	if err != nil {
		return "", fmt.Errorf("下载程序包失败：%v", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("下载程序包失败：HTTP %d", resp.StatusCode)
	}
	data, err := io.ReadAll(resp.Body)
	if err != nil {
		return "", fmt.Errorf("下载程序包失败：%v", err)
	}
	if len(data) < 50*1024 {
		return "", errors.New("下载的程序包不完整")
	}
	zr, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		return "", fmt.Errorf("程序包解析失败：%v", err)
	}
	var code []byte
	for _, f := range zr.File {
		name := strings.ReplaceAll(f.Name, "\\", "/")
		if strings.HasSuffix(name, "wangpai_client.py") {
			rc, err := f.Open()
			if err != nil {
				return "", err
			}
			code, err = io.ReadAll(rc)
			rc.Close()
			if err != nil {
				return "", err
			}
			break
		}
	}
	if len(code) == 0 {
		return "", errors.New("程序包缺少 wangpai_client.py")
	}
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		return "", err
	}
	tmp := target + ".new"
	if err := os.WriteFile(tmp, code, 0o644); err != nil {
		return "", err
	}
	if err := os.Rename(tmp, target); err != nil {
		_ = os.Remove(tmp)
		return "", err
	}
	return target, nil
}

func runtimeExeIn(dir string) string {
	for _, name := range []string{"fastdrama-runtime.exe", "wangpai-runtime.exe"} {
		p := filepath.Join(dir, name)
		if fi, err := os.Stat(p); err == nil && !fi.IsDir() {
			return p
		}
	}
	return ""
}

func findRuntimeExe(appDir string) string {
	var candidates []string
	if v := strings.TrimSpace(os.Getenv("WANGPAI_RUNTIME_DIR")); v != "" {
		candidates = append(candidates, v)
	}
	candidates = append(candidates,
		`D:\fastdrama-runtime`,
		filepath.Join(appDir, "fastdrama-runtime"),
		filepath.Join(appDir, "runtime"),
	)
	if local := os.Getenv("LOCALAPPDATA"); local != "" {
		candidates = append(candidates, filepath.Join(local, "fastdrama-runtime"))
	}
	// 兼容之前已装过 wangpai-runtime 的机器，避免重复下载
	candidates = append(candidates, `D:\wangpai-runtime`)
	if local := os.Getenv("LOCALAPPDATA"); local != "" {
		candidates = append(candidates, filepath.Join(local, "wangpai-runtime"))
	}
	for _, dir := range candidates {
		if p := runtimeExeIn(dir); p != "" {
			return p
		}
	}
	return ""
}

func setEnv(env []string, key, value string) []string {
	prefix := strings.ToUpper(key) + "="
	out := make([]string, 0, len(env)+1)
	replaced := false
	for _, item := range env {
		if strings.HasPrefix(strings.ToUpper(item), prefix) {
			if !replaced {
				out = append(out, key+"="+value)
				replaced = true
			}
			continue
		}
		out = append(out, item)
	}
	if !replaced {
		out = append(out, key+"="+value)
	}
	return out
}

func runSetupIfPresent(appDir string) bool {
	for _, name := range []string{"fastdrama-runtime-setup.exe", "wangpai-runtime-setup.exe"} {
		setup := filepath.Join(appDir, name)
		if fi, err := os.Stat(setup); err != nil || fi.IsDir() {
			continue
		}
		cmd := exec.Command(setup, "-auto")
		cmd.Dir = appDir
		_ = cmd.Run()
		return true
	}
	return false
}

func main() {
	// 避免从临时目录加载到非法 DLL
	if w, err := syscall.UTF16PtrFromString(""); err == nil {
		procSetDll.Call(uintptr(unsafe.Pointer(w)))
	}
	appDir := filepath.Dir(exePath())
	role := detectRole()
	base := baseURL()

	runtimeExe := findRuntimeExe(appDir)
	if runtimeExe == "" {
		if runSetupIfPresent(appDir) {
			runtimeExe = findRuntimeExe(appDir)
		}
	}
	if runtimeExe == "" {
		messageBox("FastDrama 海外短剧分发",
			"未找到共享运行环境。\n\n请先运行 fastdrama-runtime-setup.exe 安装运行环境（每台机器只需安装一次），\n安装完成后再启动本程序。", 0x10)
		return
	}
	runtimeDir := filepath.Dir(runtimeExe)

	script, err := ensureAppScript(appDir, role, base)
	if err != nil {
		messageBox("FastDrama 海外短剧分发", fmt.Sprintf("准备程序文件失败：\n%v", err), 0x10)
		return
	}

	env := os.Environ()
	env = setEnv(env, "WANGPAI_APP_DIR", appDir)
	env = setEnv(env, "WANGPAI_ROLE", role)
	env = setEnv(env, "WANGPAI_LAUNCHER", exePath())
	env = setEnv(env, "WANGPAI_RUNTIME_DIR", runtimeDir)
	env = setEnv(env, "WANGPAI_APP_SCRIPT", script)

	cmd := exec.Command(runtimeExe, os.Args[1:]...)
	cmd.Dir = appDir
	cmd.Env = env
	if err := cmd.Start(); err != nil {
		messageBox("FastDrama 海外短剧分发", fmt.Sprintf("启动运行环境失败：\n%v", err), 0x10)
		return
	}
	_ = cmd.Wait()
}
