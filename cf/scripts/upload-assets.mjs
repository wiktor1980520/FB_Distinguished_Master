#!/usr/bin/env node
/**
 * 把本地导出的素材上传到 R2。
 *
 * 用法：
 *   npm run assets:upload                    # 上传 ../mvp/assets 下全部素材到远端 R2
 *   npm run assets:upload -- ../mvp/assets   # 指定目录
 *   R2_LOCAL=1 npm run assets:upload         # 写入本地模拟 R2（wrangler dev 用）
 */
import { readdir, stat } from "node:fs/promises";
import { join, relative, resolve } from "node:path";
import { spawnSync } from "node:child_process";

const bucket = process.env.R2_BUCKET || "wangpai-assets";
const root = resolve(process.argv[2] || join(import.meta.dirname, "..", "..", "mvp", "assets"));
const local = process.env.R2_LOCAL === "1";

const MIME = {
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".png": "image/png",
  ".webp": "image/webp",
  ".mp4": "video/mp4",
  ".mov": "video/quicktime",
  ".webm": "video/webm",
  ".m4v": "video/mp4",
  ".m3u8": "application/vnd.apple.mpegurl",
};

function mimeOf(file) {
  const dot = file.lastIndexOf(".");
  return MIME[file.slice(dot).toLowerCase()] || "application/octet-stream";
}

async function walk(dir) {
  const out = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) out.push(...(await walk(full)));
    else if (entry.isFile()) out.push(full);
  }
  return out;
}

async function main() {
  const info = await stat(root).catch(() => null);
  if (!info || !info.isDirectory()) {
    console.error(`素材目录不存在：${root}`);
    console.error("先用 python yd_export.py export <剧ID> 导出素材，再运行本脚本。");
    process.exit(1);
  }

  const files = await walk(root);
  if (!files.length) {
    console.log(`目录为空：${root}`);
    return;
  }

  console.log(`上传 ${files.length} 个文件到 R2：${bucket}${local ? "（本地模拟）" : "（远端）"}`);
  let failed = 0;
  for (const file of files) {
    const key = `assets/${relative(root, file).split("\\").join("/")}`;
    const args = ["wrangler", "r2", "object", "put", `${bucket}/${key}`, "--file", file, "--content-type", mimeOf(file)];
    if (!local) args.push("--remote");
    const cmd = process.platform === "win32" ? "npx.cmd" : "npx";
    console.log(`\n→ ${key}`);
    const res = spawnSync(cmd, args, { stdio: "inherit" });
    if (res.status !== 0) failed += 1;
  }

  console.log(`\n完成：${files.length - failed} 成功，${failed} 失败。`);
  if (failed) process.exit(1);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
