# ncmdump-fast

一个面向批量场景的 NetEase Cloud Music `.ncm` 解密**加速器**。它**不是**新的解密算法：密钥派生、AES 解包、RC4 key-box 生成都直接调用开源项目 [ww-rm/ncmdump-py](https://github.com/ww-rm/ncmdump-py)（MIT），本项目只把最后一步"按 256 字节 key-box 循环异或"改成 NumPy 向量化运算，并增加批量处理 / 跳过重复副本 / 校验 / JSON 日志等命令行功能。解密结果是 NCM 内嵌的原始音频（FLAC/MP3 等），**不重新编码、不降低音质**。

## 致谢

- 核心解密逻辑：[ww-rm/ncmdump-py](https://github.com/ww-rm/ncmdump-py)（MIT License）。NCM 格式解析、`neteasecloudmusic` 密钥处理、RC4 变体 key-box 均来自该项目；本项目未复制其源码，仅作为依赖调用其公开 API。
- 更早的 `anonymous5l/ncmdump`、`taurusxin/ncmdump` 等 C++/Go 实现为 NCM 格式研究奠定了基础。

## 为什么快？提升原理

`ncmdump-py` 的解密核心是一个 RC4 变体：先用标准 RC4 KSA 生成 `s_box`，再据此生成一个固定的 256 字节 `key_box`。最后一步是把密文的每个字节 `b[i]` 与 `key_box[i % 256]` 异或：

```python
# 上游实现（简化）：每个字节都走一次 Python 解释器循环
plain = bytearray()
for i, b in enumerate(ciphertext):
    plain.append(b ^ key_box[i % 256])   # 1 次 Python 循环 + 1 次索引 + 1 次 XOR
```

对于一个 100 MB 的 FLAC，这就是约 1 亿次 Python 字节码迭代。Python 是解释型语言，每次循环都有对象装箱/拆箱、边界检查等开销，实测约 **4–5 秒/文件**。

本项目的做法：

```python
# 等价的向量化实现：一次性把 256 字节 key_box 扩展到密文长度，再做 NumPy 异或
key_box_np = np.frombuffer(bytes(rc4._key_box), dtype=np.uint8)
keystream  = np.resize(key_box_np, len(enc))
plain      = (np.frombuffer(enc, dtype=np.uint8) ^ keystream).tobytes()
```

`np.resize` + `^` 都是在 C 层面按 SIMD/连续内存块执行的，NumPy 的数组对象只创建一次，循环发生在编译过的 C 代码里而不是 Python 解释器里。实测单个 34 MB 文件从约 5 秒降到**毫秒级**，整体加速约 **100 倍**。

**正确性**：`--verify` 选项会用上游的逐字节实现对同一文件再解一次并逐字节比对，确保向量化结果完全一致。密钥派生部分完全没有改动，因此不存在算法偏差。

## 快速开始（3 步）

```bash
# 1. 安装依赖（Python 3.8–3.12）
pip install ncmdump-py numpy

# 2. 克隆本仓库并进入目录
git clone https://github.com/shisukondesu/ncmdump-fast.git
cd ncmdump-fast

# 3. 把放 .ncm 的文件夹路径传给脚本，输出到 ./unlocked
python -m ncmdump_fast.cli "D:\path\to\your\ncm_folder" -o unlocked
```

输出文件夹里的 `.flac`（或 `.mp3`）就是可以直接用普通播放器打开的原版音频。不想处理 `(1)` 这种重复副本时，加 `--skip-numbered`。

## 安装

需要 Python 3.8–3.12。Python 3.13 移除了标准库模块 `imghdr`，而上游 `ncmdump-py` 目前依赖它，所以暂时请用 3.8–3.12。

```bash
pip install ncmdump-py numpy
```

也可以在本仓库根目录执行 `pip install -e .`，之后用 `ncmdump-fast` 命令代替 `python -m ncmdump_fast.cli`。

## 用法

```bash
# 批量解密当前目录下所有 .ncm -> ./unlocked/
python -m ncmdump_fast.cli /path/to/ncm_folder -o /path/to/output

# 递归子目录
python -m ncmdump_fast.cli /path/to/ncm_folder -r -o unlocked

# 跳过名字以 (1)/(2) 结尾的重复下载副本
python -m ncmdump_fast.cli /path/to/ncm_folder --skip-numbered -o unlocked

# 用上游实现逐字节校验向量化结果（慢，但适合抽样验证）
python -m ncmdump_fast.cli /path/to/ncm_folder --verify -o unlocked

# 输出 JSON 处理日志
python -m ncmdump_fast.cli /path/to/ncm_folder --json-log result.json
```

输出文件名严格沿用源 `.ncm` 的主文件名，仅替换扩展名为元数据中记录的真实格式（如 `.flac`）。默认不写封面/歌词/JSON，不修改源文件。

## 法律与版权声明

- 本项目只包含通用程序代码，**不含任何音乐文件、歌词、封面、密钥、账号信息或个人数据**。
- `.ncm` 解密可能涉及受版权保护的内容。请仅在所在司法辖区法律允许的范围内使用，例如处理你合法拥有、且服务条款允许备份/格式转换的个人副本。
- 本项目与网易云音乐及任何唱片公司/版权方**无隶属、授权或背书关系**。
- 使用者需自行承担使用本项目产生的法律责任；作者与贡献者不对任何侵权或滥用行为负责。

## License

本项目代码采用 [MIT License](LICENSE)。上游依赖 `ncmdump-py` 同为 MIT，详见其仓库。
