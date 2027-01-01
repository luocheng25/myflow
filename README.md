# myflow（lite）

GPU kernel 优化的最小流程：**在聊天里做，先算最快能多快、现在差在哪，只改证明了值得改的。** 纯 Python 标准库；被测的一侧用 torch。

## 怎么用
你在聊天里说一句话就行：

> 优化 V4-Pro 的 4096 行，做到最好，别动接口，今晚接着做。

agent 会复述目标、报告差在哪和打算，然后一项一项做：改、测 1 分钟、有收益就提交并给你一张卡片。重要的技术决定它会告诉你，琐事只进记录。
完整流程只有一份，人和 agent 看同一份：[skills/myflow/SKILL.md](skills/myflow/SKILL.md)。

## 换机器
说明和工具都在这个仓库里，不放在某台机器上。选一种：
- **装成 VS Code 插件**（推荐，只做一次）：在你自己的 VS Code 里打开 [vscode://chat-plugin/install?source=luocheng25%2Fmyflow%23lite&plugin=myflow](vscode://chat-plugin/install?source=luocheng25%2Fmyflow%23lite&plugin=myflow)。它装在你这一侧，连到哪台服务器都带过去。
- **什么都不装**：在话里加一句“按 https://github.com/luocheng25/myflow/blob/lite/skills/myflow/SKILL.md 做”，agent 会自己把仓库取下来。

夜里要在服务器上接着做，那台服务器还需要 Copilot 命令行，装一次：`curl -fsSL https://gh.io/copilot-install | PREFIX=$HOME/.local bash`，并用 `gh auth login` 或 `copilot` 里的 `/login` 登录。

## 命令
```
mf start [--plan]                  记下基线，扫全部 case；--plan：还没有代码，只算参考时间
mf run "试什么，为什么" [--try a b] [--remove c d] [--cases x,y]
mf ship 卡片.md                    提交 mf run 测过的这份代码，不再重测
mf final [--push]                  收尾：全部 case 和最初的基线比，再跑仓库自己的测试；都过了才推送
mf status                          现在在做什么、等你决定什么、差距、时间花在哪
mf note "…" [--ask | --settled]    记一行；--ask：等你决定的事；--settled：你定了什么
mf keep [--stop]                   聊天没动静了，由服务器上的另一个会话接着做；--stop：把活接回来
```
任务目录里放 `task.json` 和 `adapter.py`（写法见 [docs/adapter.md](docs/adapter.md)，例子 [examples/toy](examples/toy)）。`report.md` 自动更新，是你要看的那一页：现在在做什么、等你决定什么、差距、每次提交的卡片、全过程和用时。

## 诊断表怎么看
```
case  受限于  实测 us  参考  达成率   线  多做的功  GEMM 慢  GEMM 外  读/必需  算/必需
16      带宽      717   300     42%  78%       300       16      101     2.00     1.00
```
- **参考**：必需的字节和 FLOPs 都全速、完全重叠时要多久。速度上限是本机实测的读带宽和稠密 GEMM，几秒钟测完。
- **达成率 = 参考 ÷ 实测**。线是目前好代码能做到的水平（MI325X 上实测）：受带宽限制 78%，受算力限制 75%，两者都紧 65%。
- **功率和时钟**（能读到时）：功率到顶的 case，省下的拍数会被降频吃掉，要少读、少算才会快。
- **三项加起来等于差距**：多做的功（重复读、padding）、GEMM 慢（该干的活没全速干）、GEMM 外（没有乘加的 kernel，等链路和最慢的卡）。
- 它们说明该看哪里；能省多少，由移除实验回答。

## mf 会拒绝什么
- 提交没测过的代码；测过的尺寸里有输出错的，或者变慢的。没测的尺寸由 `mf final` 兜底。
- 改了范围外的文件、代码里还留着试验开关、卡片缺内容或太长：不提交。
- 要测的名字在改动里找不到（拼错了测出来只会是原版）：不测。
- 版本太多、硬件队列不够（会慢几十倍）：自动分批，还不够就不测。
- 服务器上的另一个会话正在做这个任务：先 `mf keep --stop` 把活接回来，两边不同时改。

## 没人看着时怎么接着做
`mf keep` 在服务器上留一个独立的小进程，和 VS Code、网络都没关系。它只看一件事：聊天有没有新动静。
- 30 分钟没有动静，就用 Copilot 命令行另开一个会话，从磁盘上的记录接着做，模型和推理强度跟原来一样。不去碰你的聊天：两个程序同时开一个会话会互相卡死。
- 它自己崩了、卡住了，重启再接；服务器也没有网，每隔 5 分钟再试；连着两次没有进展就停下，等你来看。
- 不推送；要你决定的事只记下来。你回来后运行 `mf keep --stop`，会列出你不在时做了什么。
- 管不了的：服务器或容器自己重启。

## 怎么测的
- 新旧版本各有自己的进程，同时在、轮流测，互不影响。
- 每次调用前先读 512 MB 冲掉缓存、对齐各卡，这段不计时。和真实用法（8 层轮着调，各有自己的权重）核对过：1–4 行最多差 4 个百分点，8–256 行最多差 2 个。
- 每次启动进程，内存和队列的位置都不同，同一份代码就能差 1%–2%，中等大小（0.8–1.2 毫秒）偶尔差 5%；一次启动内部的误差（±）看不到它。小于 2% 的差别不要当真。看着慢了的，原样再 `mf run` 一次，几次会取平均；准数看 `mf final`（两次启动的平均）。
- 每轮约 0.6 秒连续调用，结论确定就停，最多 8 轮。用 700 次历史对比回放：只要 55% 的轮数，9 个结论不同，166 次变慢一次没漏。
- 输出和参考比，再连续调用几秒逐次比对，抓偶发的竞争错误。
- 有别人的任务上了同一张卡，这一轮作废，等它结束再测。
- 卡死、崩溃会立刻结束并报出原因：每件事最多等以往最长用时的 3 倍；卡死时，每张卡停在哪一行也会写进日志。

## 文件
| | |
|---|---|
| [myflow/method.py](myflow/method.py) | 分析方法：参考时间、三个原因、什么时候算有结论。纯函数，先读它 |
| [myflow/cli.py](myflow/cli.py) | 各个命令和拒绝规则 |
| [myflow/keep.py](myflow/keep.py) | 聊天没动静时谁来接着做 |
| [myflow/bench.py](myflow/bench.py) | 起各版本的进程，轮流测 |
| [myflow/adapter.py](myflow/adapter.py) | 被测进程这一侧：计时、计数器、输出摘要 |
| [myflow/gpus.py](myflow/gpus.py)、[repo.py](myflow/repo.py)、[report.py](myflow/report.py)、[peak.py](myflow/peak.py) | 占卡、git、打印、测本机上限 |
| [docs/](docs) | 适配脚本；带宽、算力两份优化清单 |
| [knowledge/](knowledge) | 以前踩过的坑，每张卡片一条 |
| [opt_myflow.md](opt_myflow.md) | myflow 自己的优化目标和过程，只追加 |

测试：`python3 -m unittest tests/test_mf.py`（不需要 GPU，约 5 分钟）。

`main` 分支是完整版（多 agent、网页、复核、归档）；lite 去掉了这些，两者的任务目录不通用。
