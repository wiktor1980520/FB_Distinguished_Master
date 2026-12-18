@echo off
setlocal EnableExtensions
chcp 65001 >nul
title 王牌智媒客户端安装

rem ================= 配置 =================
set "BASE=https://wp.1024byte.net"
if not "%WANGPAI_BASE%"=="" set "BASE=%WANGPAI_BASE%"
set "DIR=%LOCALAPPDATA%\WangpaiClient"
if not "%~1"=="" set "DIR=%~1"
if not "%WANGPAI_DIR%"=="" set "DIR=%WANGPAI_DIR%"

echo ==============================================
echo  王牌智媒客户端安装（仅下载 exe）
echo  服务器：%BASE%
echo  安装目录：%DIR%
echo ==============================================
echo.

if not exist "%DIR%" mkdir "%DIR%" >nul 2>nul
if not exist "%DIR%" goto dir_fail

rem ================= 1. 下载发布程序 =================
echo [1/2] 下载发布程序 wangpai-publish.exe…
curl.exe -fL --retry 2 --connect-timeout 20 -o "%DIR%\wangpai-publish.exe" "%BASE%/download/wangpai-publish.exe?t=%RANDOM%"
if errorlevel 1 goto publish_fail
if not exist "%DIR%\wangpai-publish.exe" goto publish_fail
for %%A in ("%DIR%\wangpai-publish.exe") do if %%~zA LSS 5000000 goto publish_fail
echo [1/2] 发布程序已下载

rem ================= 2. 下载选剧程序 =================
echo [2/2] 下载选剧程序 wangpai-pull.exe…
curl.exe -fL --retry 2 --connect-timeout 20 -o "%DIR%\wangpai-pull.exe" "%BASE%/download/wangpai-pull.exe?t=%RANDOM%"
if errorlevel 1 echo       [提示] 选剧程序下载失败，可稍后在下载页单独下载。
if exist "%DIR%\wangpai-pull.exe" echo [2/2] 选剧程序已下载

rem ================= 创建桌面快捷方式（直接指向 exe） =================
set "TARGET_DIR=%DIR%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws=New-Object -ComObject WScript.Shell; $d=[Environment]::GetFolderPath('Desktop'); $dir=$env:TARGET_DIR; foreach($p in @(@('王牌发布程序','wangpai-publish.exe'),@('王牌选剧程序','wangpai-pull.exe'))){ $exe=Join-Path $dir $p[1]; if(Test-Path $exe){ $s=$ws.CreateShortcut((Join-Path $d ($p[0]+'.lnk'))); $s.TargetPath=$exe; $s.WorkingDirectory=$dir; $s.Save() } }" >nul 2>nul

echo.
echo ==============================================
echo  安装完成
echo ==============================================
echo  安装目录：%DIR%
echo.
echo  启动方式：
echo    · 发布程序：桌面「王牌发布程序」或双击 wangpai-publish.exe
echo    · 选剧程序：桌面「王牌选剧程序」或双击 wangpai-pull.exe
echo.
echo  升级说明：
echo    · 在客户端里点「检查更新」即可自动下载新版 exe 并替换重启
echo    · 不再提供 py 源码下载
echo.
echo  旧版迁移（可选）：
echo    · 把旧目录里的 .state 文件夹和 config.json 复制到上方安装目录后再启动
echo    · 可沿用原来的 FB 登录态、机器配置与本地缓存
echo.
pause
exit /b 0

:dir_fail
echo [错误] 无法创建安装目录：%DIR%
echo 请确认目录可写，或指定其他目录，例如：install_env.bat "D:\wangpai"
pause
exit /b 1

:publish_fail
echo [错误] 下载发布程序失败，请检查网络或服务器地址：%BASE%
pause
exit /b 1
