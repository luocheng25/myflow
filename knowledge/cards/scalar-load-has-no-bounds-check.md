---
name: scalar-load-has-no-bounds-check
kind: pitfall
summary: 把 buffer 读换成标量读（s_buffer_load）能少排一轮队，但 FlyDSL 的描述符不给长度就等于不检查边界：grid 取整多出来的空工作组会读到缓冲外，输出照样逐位正确，缓冲正好在显存段末尾才崩
applies: gfx942，FlyDSL 用 rocdl.make_buffer_ptr + s_buffer_load 的 kernel；派发数按 32 之类取整、空组靠读到的块号自己退出的写法
confidence: high
evidence: luocheng25/aiter 的 pr-10190-myflow：75cecd2d0 引入，58c3f5eeb 修复；soffset 在 MI325X 上用单独的小 kernel 测，2027-01-02
source: Flash 各档 batch 优化，2027-01-01
---
**症状**：全部逐位检查、连续几千次调用都对；很久以后在别的尺寸扫描时偶然报 Memory Fault Error。

**原因**：原来的 buffer 读带着长度，越界返回 0，空组读到 0 块就退出。`rocdl.make_buffer_ptr(p)` 不传长度时按最大值填，标量读就直接去读后面的地址。PyTorch 的缓冲挨着放，读到的是邻居，数值碰巧也让它退出。

**解决**：给 `make_buffer_ptr` 传缓冲的字节数，越界返回 0，速度一样。
另外：标量缓存只在 kernel 开始时刷新，运行中还会变的值（到达标志、计数）不能这样读。

**带长度的 buffer 读写不用担心**：`voffset` 加 `soffset` 超出长度，读到的都是 0（MI325X 实测，超出 4 B 到 1.25 GiB 都是）。LLVM 的说明写 `soffset` 不参与检查，在 gfx942 上不成立，不要照它去改代码。

**怎么查**：每块缓冲贴着自己那段显存的末尾放，后面没有映射，越界立刻报错。`mf final` 会自动做。
