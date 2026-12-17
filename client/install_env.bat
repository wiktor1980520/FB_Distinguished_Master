@echo off
setlocal EnableExtensions
title 王牌智媒 客户端运行环境安装

rem ================= 配置 =================
set "BASE=https://wp.1024byte.net"
if not "%WANGPAI_BASE%"=="" set "BASE=%WANGPAI_BASE%"
set "PY_VER=3.12.10"
set "DIR=%LOCALAPPDATA%\WangpaiClient"
if not "%~1"=="" set "DIR=%~1"
if not "%WANGPAI_DIR%"=="" set "DIR=%WANGPAI_DIR%"
set "MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple"

echo ==============================================
echo  王牌智媒 客户端运行环境安装
echo  服务器：%BASE%
echo  安装目录：%DIR%
echo ==============================================
echo.

if not exist "%DIR%" mkdir "%DIR%" >nul 2>nul
if not exist "%DIR%" goto dir_fail

rem ================= 1. 查找或安装 Python 3.12 =================
set "PY="
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY if exist "%ProgramFiles%\Python312\python.exe" set "PY=%ProgramFiles%\Python312\python.exe"
if not defined PY for /f "delims=" %%P in ('py -3.12 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%P"
if defined PY goto python_ready

echo [1/5] 未检测到 Python 3.12，开始下载并安装…
set "PYINST=%TEMP%\python-%PY_VER%-amd64.exe"
if exist "%PYINST%" del /q "%PYINST%" >nul 2>nul
curl.exe -fL --retry 2 --connect-timeout 20 -o "%PYINST%" "https://registry.npmmirror.com/-/binary/python/%PY_VER%/python-%PY_VER%-amd64.exe"
if errorlevel 1 curl.exe -fL --retry 2 --connect-timeout 20 -o "%PYINST%" "https://mirrors.huaweicloud.com/python/%PY_VER%/python-%PY_VER%-amd64.exe"
if errorlevel 1 curl.exe -fL --retry 2 --connect-timeout 20 -o "%PYINST%" "https://www.python.org/ftp/python/%PY_VER%/python-%PY_VER%-amd64.exe"
if errorlevel 1 goto python_dl_fail
if not exist "%PYINST%" goto python_dl_fail
for %%A in ("%PYINST%") do if %%~zA LSS 20000000 goto python_dl_fail
echo       正在静默安装 Python %PY_VER%，大约需要 1-2 分钟…
start "" /wait "%PYINST%" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_launcher=0
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY if exist "%ProgramFiles%\Python312\python.exe" set "PY=%ProgramFiles%\Python312\python.exe"
if not defined PY goto python_install_fail
del /q "%PYINST%" >nul 2>nul

:python_ready
echo [1/5] Python 就绪：%PY%

rem ================= 2. 创建独立虚拟环境 =================
echo [2/5] 准备 Python 虚拟环境…
if exist "%DIR%\venv\Scripts\python.exe" goto venv_ready
"%PY%" -m venv "%DIR%\venv"
if errorlevel 1 goto venv_fail
if not exist "%DIR%\venv\Scripts\python.exe" goto venv_fail

:venv_ready
set "VPY=%DIR%\venv\Scripts\python.exe"
echo [2/5] 虚拟环境就绪：%DIR%\venv

rem ================= 3. 安装依赖 playwright =================
echo [3/5] 安装依赖 playwright…
"%VPY%" -m pip install --disable-pip-version-check -q playwright -i "%MIRROR%"
if errorlevel 1 "%VPY%" -m pip install --disable-pip-version-check -q playwright
if errorlevel 1 goto pip_fail
echo [3/5] 依赖安装完成

rem ================= 4. 下载客户端程序 =================
echo [4/5] 下载客户端程序…
curl.exe -fsSL --retry 2 --connect-timeout 20 -o "%DIR%\wangpai_client.py" "%BASE%/download/wangpai_client.py?t=%RANDOM%"
if errorlevel 1 goto client_dl_fail
if not exist "%DIR%\wangpai_client.py" goto client_dl_fail
for %%A in ("%DIR%\wangpai_client.py") do if %%~zA LSS 100000 goto client_dl_fail
findstr /C:"CLIENT_VERSION" "%DIR%\wangpai_client.py" >nul
if errorlevel 1 goto client_dl_fail
echo [4/5] 客户端程序已下载

rem ================= 5. 准备 Chromium 浏览器 =================
echo [5/5] 检查 Playwright Chromium 浏览器，首次可能需要几分钟…
"%VPY%" -m playwright install chromium
if errorlevel 1 echo       [提示] 浏览器未准备完成，首次启动客户端时会自动重试下载。

rem ================= 创建启动脚本与桌面快捷方式 =================
set "VPYW=%DIR%\venv\Scripts\pythonw.exe"
set "VPY_RUN=pythonw.exe"
if not exist "%VPYW%" set "VPY_RUN=python.exe"

> "%DIR%\start-publish.bat" echo @echo off
>> "%DIR%\start-publish.bat" echo set "WANGPAI_ROLE=publish"
>> "%DIR%\start-publish.bat" echo cd /d "%%~dp0"
>> "%DIR%\start-publish.bat" echo "%%~dp0venv\Scripts\%VPY_RUN%" "%%~dp0wangpai_client.py"

> "%DIR%\start-pull.bat" echo @echo off
>> "%DIR%\start-pull.bat" echo set "WANGPAI_ROLE=pull"
>> "%DIR%\start-pull.bat" echo cd /d "%%~dp0"
>> "%DIR%\start-pull.bat" echo "%%~dp0venv\Scripts\%VPY_RUN%" "%%~dp0wangpai_client.py"

set "TARGET_DIR=%DIR%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws=New-Object -ComObject WScript.Shell; $d=[Environment]::GetFolderPath('Desktop'); $dir=$env:TARGET_DIR; foreach($p in @(@('王牌发布程序','start-publish.bat'),@('王牌选剧程序','start-pull.bat'))){ $s=$ws.CreateShortcut((Join-Path $d ($p[0]+'.lnk'))); $s.TargetPath=(Join-Path $dir $p[1]); $s.WorkingDirectory=$dir; $s.Save() }" >nul 2>nul

echo.
echo ==============================================
echo  安装完成
echo ==============================================
echo  安装目录：%DIR%
echo.
echo  启动方式：
echo    · 发布程序：双击 %DIR%\start-publish.bat 或桌面「王牌发布程序」
echo    · 选剧程序：双击 %DIR%\start-pull.bat 或桌面「王牌选剧程序」
echo.
echo  升级说明：
echo    · 以后升级只需在客户端里点「检查更新」，自动替换 wangpai_client.py 即可
echo    · 不再下载替换 exe，不会出现升级后 DLL 报错
echo.
echo  旧版迁移（可选）：
echo    · 把旧 exe 目录里的 .state 文件夹和 config.json 复制到上方安装目录后再启动
echo    · 可沿用原来的 FB 登录态、机器配置与本地缓存
echo.
pause
exit /b 0

:dir_fail
echo [错误] 无法创建安装目录：%DIR%
echo 请确认目录可写，或指定其他目录，例如：install_env.bat "D:\wangpai"
pause
exit /b 1

:python_dl_fail
echo [错误] Python 安装包下载失败，请检查网络后重试本脚本
pause
exit /b 1

:python_install_fail
echo [错误] Python 静默安装未成功，请手动安装 Python 3.12 后重新运行本脚本
echo 下载地址：https://www.python.org/downloads/release/python-31210/
pause
exit /b 1

:venv_fail
echo [错误] 创建 Python 虚拟环境失败
pause
exit /b 1

:pip_fail
echo [错误] 安装 playwright 依赖失败，请检查网络后重试本脚本
pause
exit /b 1

:client_dl_fail
echo [错误] 下载客户端程序失败，请检查网络或服务器地址：%BASE%
pause
exit /b 1
