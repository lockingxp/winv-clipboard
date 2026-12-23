#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""为 GitHub 账号下所有非 fork 仓库的 README 统一添加老派软件风格字符画头部。

用法：/usr/bin/python3 tools/add_ascii_headers.py [GitHub 用户名]

- 默认用户名 lockingxp；需 gh CLI 已登录（gh auth status 可查）；
- 字符画统一取自本仓库 README 顶部代码块；
- 仅在现有 README 前置字符画块，不改动原有内容；
- 无 README 的仓库自动创建含字符画的最小 README；
- 已有头部的仓库与 fork 仓库自动跳过（fork 的 README 归上游项目）；
- 通过 GitHub Contents API 直改默认分支，免本地 git 推送。
"""

import base64
import json
import os
import re
import shutil
import subprocess
import sys

DEFAULT_OWNER = "lockingxp"
SIGNATURE = "____   _____"  # 字符画首行特征（用于跳过已改造仓库）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GH = shutil.which("gh")
if GH is None:
    raise SystemExit("错误：未找到 gh CLI（需安装并登录 GitHub CLI，gh auth status 可查）")


def gh(*args, input_text=None):
    # gh 绝对路径；参数来自 GitHub API 元数据，不含 shell 元字符
    return subprocess.run([GH, *args], capture_output=True, text=True,  # noqa: S603
                          input=input_text)


def load_art_block():
    """从本仓库 README 顶部提取字符画代码块，保证全账号头部统一。"""
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
        src = f.read()
    m = re.match(r"```\n(.*?)\n```\n", src, re.S)
    if not m:
        raise SystemExit("错误：无法从本仓库 README 提取字符画代码块")
    return "```\n%s\n```\n" % m.group(1)


def main():
    owner = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_OWNER
    art_block = load_art_block()

    repos = json.loads(
        gh("repo", "list", "--limit", "100", "--json", "name,isFork,description").stdout)

    for repo in repos:
        name = repo["name"]
        if repo["isFork"]:
            print("%-28s SKIP（fork，README 归上游项目）" % name)
            continue

        r = gh("api", "repos/%s/%s/readme" % (owner, name))
        if r.returncode != 0:
            desc = (repo.get("description") or "").strip()
            body = "# %s\n\n%s\n" % (name, desc)
            new = art_block + "\n" + body
            payload = {"message": "docs: 创建含老派字符画头部的 README",
                       "content": base64.b64encode(new.encode("utf-8")).decode("ascii")}
            u = gh("api", "-X", "PUT", "repos/%s/%s/contents/README.md" % (owner, name),
                   "--input", "-", input_text=json.dumps(payload))
            print("%-28s %s" % (name, "CREATED（原无 README）" if u.returncode == 0
                                else "FAIL: " + u.stderr.strip()[:120]))
            continue

        data = json.loads(r.stdout)
        if not data["path"].endswith((".md", ".markdown")):
            print("%-28s SKIP（README 为 %s，非 Markdown，需人工处理）" % (name, data["path"]))
            continue
        content = base64.b64decode(data["content"]).decode("utf-8")
        if SIGNATURE in content[:1500]:
            print("%-28s SKIP（已有字符画头部）" % name)
            continue

        new = art_block + "\n" + content
        payload = {"message": "docs: README 添加老派软件风格字符画头部",
                   "content": base64.b64encode(new.encode("utf-8")).decode("ascii"),
                   "sha": data["sha"]}
        u = gh("api", "-X", "PUT", "repos/%s/%s/contents/%s" % (owner, name, data["path"]),
               "--input", "-", input_text=json.dumps(payload))
        title = next((ln[2:].strip() for ln in content.splitlines()
                      if ln.startswith("# ")), "")
        print("%-28s %s" % (name, "OK（%s）" % title if u.returncode == 0
                            else "FAIL: " + u.stderr.strip()[:120]))


if __name__ == "__main__":
    main()
