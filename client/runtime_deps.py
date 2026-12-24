"""运行环境依赖清单模块。

仅用于 PyInstaller 静态收集 wangpai_client.py 在函数内部懒加载的第三方与标准库模块，
运行时不会直接导入本模块。
"""
import base64
import ctypes
import hashlib
import hmac
import io
import json
import math
import os
import queue
import random
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import tkinter as tk
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk

from PIL import Image, ImageDraw, ImageFont
from playwright._impl._driver import compute_driver_executable, get_driver_env
from playwright.sync_api import sync_playwright

try:
    import openpyxl  # noqa: F401
except Exception:
    pass
try:
    import xlrd  # noqa: F401
except Exception:
    pass
try:
    import hitlist_collector  # noqa: F401
except Exception:
    pass
