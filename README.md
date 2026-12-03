# 纸艺拼窗课堂

周末纸艺班的老师录入纸样的左右裁口和试拼配对，冻结后发给两桌。学员拿到真实网页，断开教室台后仍可从有效选项中选裁。助教收取桌端固定实裁单，按两张纸片的实际裁口验收并留样。

## 运行

需要 Python 3.11。服务只监听本机环回地址。三条命令在项目根目录的三个终端分别启动，两桌和教室台各使用自己的 SQLite 文件。

```sh
python3 -B -m cut.http --db left.sqlite3 --desk left --side left --port 8091
python3 -B -m cut.http --db right.sqlite3 --desk right --side right --port 8092
python3 -B -m lesson.console --db classroom.sqlite3 --port 8090 --desk left=http://127.0.0.1:8091 --desk right=http://127.0.0.1:8092
```

在浏览器打开 `http://127.0.0.1:8090/` 办理开课、校样、发行和验收。可按开课结果或领页结果的链接进入桌端。已加载的工作页直接提交到对应工作台，教室台停止期间也可办理本桌实裁。纸片由学员手工裁切，网页确认后记录实际出片。

- 正常回归 `python3 -B check_project.py`。项目运行平台在物化时提供该入口，它从项目根目录运行完整 `unittest` 套件。独立运行原套件可用 `python3 -B -m unittest discover`。
- 课堂演示 `python3 -B -m tests.demo`。在隔离的临时目录启动三个环回服务，读取 `samples/weekend.json`，用两桌实际返回的 HTML 操作完成演示。退出码 0 表示演示完成，1 表示业务断言失败，2 表示环境或运行失败。

同一库重启时保留已有记录。开课输入中的窗口按具名集合识别，同课同桌同窗重试返回原课及入口。原首版内容可以重试读取当前状态。显式冻结会生成新稿，已绑定拼窗始终引用其原冻结稿。两桌库须分别用原桌标识和侧别重开。三个服务用于受信任的本机课堂，配置的桌端来源承担办件与实裁回报。

## 一堂课的样例

1. 用样例 `open` 开课，得到 `weekend` 的 `w1` 和两桌入口。
2. 用 `proof` 冻结图稿。A1 与 A2 都是 12 毫米，仍是两个裁口。左 A1 可与右 B1、B2 试拼，左 A2 只可与右 B1 试拼。试拼表按左、右标签排序，重复的合法对归并。布尔值、非整数、空标签、重复同侧标签和坏配对都拒绝冻结。
3. 将稿号绑定到 `w1`，用 `initial` 登记首版，右桌先领到 B1、B2。保留右桌原页面。
4. 用 `revision` 改版。A1 可领，A2 待查。换版只调整拟发候选，右桌已领的两种出片仍约束左桌。
5. 右桌若先闭止 B2，旧 B2 操作无法首次实裁。助教在教室台取到正式闭止回报前，A2 仍待查。收回报后可在新版领 A2，右桌仍可用旧页裁 B1。
6. 另一条路线中，右桌若已裁 B2，再请求闭止返回原实裁单。回报到达后 A2 不相容，左桌可领 A1。重交同一实裁操作只取回原单。
7. 助教取两张正式实裁回报，分别填写左、右实裁号申请验收。记录固定稿号、实际裁口、两张实裁号和各自领页出处。课内各窗均验收后可以收课，再按原验收号查询留样。

## 教室台 JSON 接口

POST 使用 UTF-8 `application/json`。`session` 与 `window` 一起标识拼窗。表中的 `id` 指向该行说明的编号。网页提交调用相同办理入口。

| 方法和入口 | 输入 | 返回 |
| --- | --- | --- |
| `POST /open` | `session`, `windows` 字符串数组, `desks` 含 `left` 与 `right` 桌名 | 原课、拼窗及两桌入口 |
| `GET /session` | `session` | 原课、拼窗、桌端入口及结课状态 |
| `POST /freeze` | `pattern`, `left`, `right`, `pairs`。每侧为 `label` 和整数 `mm` 的对象数组，配对为 `[左标签, 右标签]` | 固定稿号及校样 |
| `GET /proof` | 冻结稿 `id` | 原校样 |
| `POST /bind` | `session`, `window`, `proof` | 已绑定拼窗 |
| `GET /window` | `session`, `window` | 拼窗归属及绑定 |
| `POST /initialize_issue`、`POST /edit` | `session`, `window`, `candidates` 含左右候选数组 | 当前发行版、候选资格和已收实裁 |
| `GET /issue` | `session`, `window` | 当前发行版及资格 |
| `POST /issue_page` | `session`, `window`, `desk`, 整数 `revision` | 固定领页出处及各裁口投递结果 |
| `POST /deliver` | 领页出处 `id` | 同出处投递结果 |
| `POST /receipt` | `session`, `window`, `desk`, `id` | 从预设桌端拉取的正式回报及最新资格 |
| `POST /assemble` | `session`, `window`, `left`, `right` 两张实裁号 | 固定验收 |
| `GET /archive` | 验收 `id` | 固定留样 |
| `POST /close` | `session` | 已结课的原课 |

`available` 为可领，`pending` 为待查，`incompatible` 为不相容。本桌终态用 `closed` 或 `completed` 显示。无对侧已发结果时，拟领整组须在对侧拟发候选中有共同搭档。有对侧未结清承诺时逐项检查整个可兑现范围。正式实裁结清后只检查实际裁口。领页承诺在实际发送前写入，`unknown` 仍占同一承诺，可按原版重领或按编号补投。补投旧版沿用原裁口出处。相同版次上的新安全裁口有自己的出处。

## 桌端接口与失败语义

- `POST /grants` 是教室台的领页投递入口，内容为含固定出处的 `grant` 对象。重复投递保留原办件和结局。
- `GET /cut_page?session=…&window=…` 显示本桌办件。`POST /choose` 受理表单的 `operation`、`session`、`window`、`grant_id`、`choice`。选裁和闭止在同一桌库写事务中排序。一次闭止作用于该拼窗在本桌的对应裁口，旧版补投仍保留闭止。实裁后网页回显固定单。
- `GET /receipt?id=…` 从原桌端读取实际单或闭止结论。教室台按已登记的桌端和领页出处核对，重复收件沿用原结论。可暂扣读取而继续办理本桌操作。
- 无效输入返回 400，未知课次、办件或单号返回 404，冲突、错窗、错侧或不具备资格返回 409。业务错误包含 `error` 和 `message`。教室台暂时无法访问指定桌端回报时返回 503，原资格继续生效。正式验收根据冻结配对表和两张实裁单，不以毫米数相等代替试拼关系。

## 先裁练习

`FIRST_CUT.md` 是先裁练习的办理约定；实现位于 `firstcut/` 包，复用同一套课次、冻结稿、桌库和正式回报。

- 教室台 `POST /first/open` 在**已绑冻结稿且未发普通领页**的拼窗上开办练习：固定左右候选（两侧非空、未知裁口 400、每项在对侧候选中至少有冻结表确认的搭档，否则 409），向两桌投递固定候选与对桌协调地址，返回 `entries` 工作页和 `delivery`（`delivered`/`unknown`）。同窗同候选重投原办件，改报候选 409。练习窗的普通 `initialize_issue`、`edit`、`issue_page`、桌端 `/grants` 与 `/choose` 一律 409，不能绕办；普通窗与旧留样不变。
- 裁桌 `GET /cut_page` 在练习窗显示练习工作页；JSON 入口为 `GET /first/state`、`POST /first/claim`（200 带许可号 / 202 待核 / 409 另一桌获准）、`POST /first/inspect`（核对桌正式首裁单，不可读时 202 待核，串窗串桌失格 409，未知号 404）、`POST /first/cut`（先裁凭本桌唯一许可；接裁须核到同窗首裁单且选择在冻结相容候选内；同号同参复领原单，同号改参或改办理 409；无许可、不相容 409 且不添实裁）、`GET /first/request`。
- 许可号由获胜申请的侧别与请求号确定性派生，两桌经 `/first/peer/sync` 交换申请集合后收敛为全窗唯一许可；失答/丢包只落待核，原号重投核回同一结果。获准桌可断开对桌先裁一次；接裁桌凭 `GET /receipt` 与 `/first/link` 核对首裁原单。
- 教室台原 `POST /receipt` 自动识别练习窗并核收原单与承接链；原 `POST /assemble` 对练习窗校验两张原单属于同一许可、先裁/接裁角色与首尾链及冻结配对，`GET /archive` 的练习留样额外含 `practice.permission_id`、`practice.first_side`、`practice.first_receipt_id` 与完整首裁单。各台重开原库可经 `/first/state`、`/first/request` 与 `/archive` 续办查回。
- 练习核验在 `tests/test_first_cut.py`（含中继断连、`drop_next` 丢包、双桌争抢收敛、串窗借用、重开续办）；课堂演示 `python3 -B -m tests.first_demo` 走完整样例并打印 JSON；`python3 -B -m tests.demo` 依次运行普通回归演示与练习演示。`python3 -B first_cut_lab.py serve` 启动三台环回服务并预置 `weekend` 的 `w1/w2` 校样绑定，教室主页提供“开办先裁练习”表单。
