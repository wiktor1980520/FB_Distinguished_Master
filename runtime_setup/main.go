// 王牌分发客户端共享运行环境安装程序。
// 运行环境压缩包内嵌在安装 exe 中，每台机器下载并运行一次即可；
// 默认安装到 D:\wangpai-runtime（D 盘不可用时回退到 %LOCALAPPDATA%\wangpai-runtime）。
package main

import (
	"archive/zip"
	"bytes"
	_ "embed"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"
)

const runtimeVersion = "2026-12-25-r1"

//go:embed wangpai-runtime.zip
var runtimeZip []byte

type runtimeMarker struct {
	Version     string `json:"version"`
	InstalledAt string `json:"installed_at"`
}

func defaultTarget() string {
	if _, err := os.Stat(`D:\`); err == nil {
		return `D:\fastdrama-runtime`
	}
	if local := os.Getenv("LOCALAPPDATA"); local != "" {
		return filepath.Join(local, "fastdrama-runtime")
	}
	return `C:\fastdrama-runtime`
}

func readMarker(dir string) string {
	data, err := os.ReadFile(filepath.Join(dir, "runtime.json"))
	if err != nil {
		return ""
	}
	var m runtimeMarker
	if json.Unmarshal(data, &m) != nil {
		return ""
	}
	return m.Version
}

func extractTree(zr *zip.Reader, dest string) error {
	var total uint64
	for _, f := range zr.File {
		total += f.UncompressedSize64
	}
	if total == 0 {
		return fmt.Errorf("运行环境压缩包为空")
	}
	var done uint64
	lastPct := -1
	for _, f := range zr.File {
		name := strings.ReplaceAll(f.Name, "\\", "/")
		if name == "" {
			continue
		}
		clean := filepath.Clean(filepath.FromSlash(name))
		if strings.HasPrefix(clean, "..") || filepath.IsAbs(clean) {
			return fmt.Errorf("非法路径：%s", f.Name)
		}
		target := filepath.Join(dest, clean)
		if f.FileInfo().IsDir() {
			if err := os.MkdirAll(target, 0o755); err != nil {
				return err
			}
			continue
		}
		if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
			return err
		}
		rc, err := f.Open()
		if err != nil {
			return err
		}
		out, err := os.OpenFile(target, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, f.Mode()|0o600)
		if err != nil {
			rc.Close()
			return err
		}
		_, err = io.Copy(out, rc)
		rc.Close()
		closeErr := out.Close()
		if err != nil {
			return err
		}
		if closeErr != nil {
			return closeErr
		}
		done += f.UncompressedSize64
		pct := int(done * 100 / total)
		if pct/5 != lastPct/5 || pct == 100 {
			fmt.Printf("解压中... %d%%\n", pct)
			lastPct = pct
		}
	}
	return nil
}

func main() {
	dirFlag := flag.String("dir", "", "安装目录（默认 D:\\fastdrama-runtime）")
	autoFlag := flag.Bool("auto", false, "由启动器自动调用，不输出结束提示")
	forceFlag := flag.Bool("force", false, "强制重新安装")
	flag.Parse()

	target := strings.TrimSpace(*dirFlag)
	if target == "" {
		target = defaultTarget()
	}
	absTarget, err := filepath.Abs(target)
	if err == nil {
		target = absTarget
	}
	fmt.Printf("FastDrama 客户端 · 共享运行环境安装程序 (%s)\n", runtimeVersion)
	fmt.Printf("安装目录：%s\n", target)

	if !*forceFlag && readMarker(target) == runtimeVersion {
		if _, err := os.Stat(filepath.Join(target, "fastdrama-runtime.exe")); err == nil {
			fmt.Println("当前已安装相同版本的运行环境，无需重复安装。")
			if !*autoFlag {
				fmt.Println("如需重装可加参数 -force。")
			}
			return
		}
	}

	zr, err := zip.NewReader(bytes.NewReader(runtimeZip), int64(len(runtimeZip)))
	if err != nil {
		fmt.Printf("安装失败：运行环境包损坏：%v\n", err)
		os.Exit(1)
	}
	tmp := fmt.Sprintf("%s.tmp-%d", target, time.Now().UnixNano())
	_ = os.RemoveAll(tmp)
	if err := os.MkdirAll(tmp, 0o755); err != nil {
		fmt.Printf("安装失败：无法创建目录：%v\n", err)
		os.Exit(1)
	}
	fmt.Println("开始解压运行环境...")
	if err := extractTree(zr, tmp); err != nil {
		_ = os.RemoveAll(tmp)
		fmt.Printf("安装失败：%v\n", err)
		os.Exit(1)
	}
	// 写入版本标记
	marker := runtimeMarker{Version: runtimeVersion, InstalledAt: time.Now().Format(time.RFC3339)}
	if data, err := json.MarshalIndent(marker, "", "  "); err == nil {
		_ = os.WriteFile(filepath.Join(tmp, "runtime.json"), data, 0o644)
	}
	if err := os.RemoveAll(target); err != nil {
		_ = os.RemoveAll(tmp)
		fmt.Printf("安装失败：无法替换旧运行环境（请先关闭正在运行的发布/选剧程序）：%v\n", err)
		os.Exit(1)
	}
	if err := os.Rename(tmp, target); err != nil {
		_ = os.RemoveAll(tmp)
		fmt.Printf("安装失败：无法移动到目标目录：%v\n", err)
		os.Exit(1)
	}
	fmt.Println("运行环境安装完成。")
	fmt.Println("之后运行程序目录下的 fastdrama-publish.exe 或 fastdrama-pull.exe 即可；")
	fmt.Println("程序更新只会下载几百 KB 的程序包。")
}
