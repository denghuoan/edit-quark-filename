# 夸克网盘网页端批量改名

这是一个 Python 网页自动化工具。它会读取当前打开文件夹中的文件名，按 `rules.json` 生成预览；只有你输入 `YES` 后才真正执行。

## 安装

```bash
python3 -m pip install playwright
python3 -m playwright install chromium
```

## 输入改名规则

直接编辑 `rules.json`：

- `only_if_contains`：只处理包含指定文字的文件；留空代表全部。
- `replacements`：普通文字替换，可以配置多组。
- `regex`：正则表达式替换，不需要时留空。
- `prefix` / `suffix`：增加前缀或后缀。
- `preserve_extension`：保留文件扩展名，建议保持 `true`。
- `numbering`：是否增加连续编号，以及起始值、位数和位置。

## 运行

```bash
python3 quark_renamer.py
```

首次运行会打开浏览器。登录夸克网盘并进入目标文件夹，再回到终端按回车。脚本会显示完整的“旧名称 -> 新名称”预览。

## 注意

夸克网页的页面结构可能更新。如果脚本能打开网页但读取不到文件，通常只需调整 `rules.json` 末尾的 `selectors`。建议第一次先用一个只含少量测试文件的文件夹验证。

失败项目会写入 `rename_failures.json`。
