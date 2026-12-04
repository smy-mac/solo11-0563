# 楼顶摆台

用 Python 3.11+、SQLite 和标准库运行的离线缩尺教学模型。参数、载荷和阈值均为虚构数据。仅供课堂复演，禁止用于真实设施连接、控制、工程设计或现场操作。

## 从仓库根目录运行

```sh
work=$(mktemp -d)
python3 -B -m roofdamper --help
python3 -B -m roofdamper --db "$work/classroom.sqlite" init
python3 -B -m roofdamper --db "$work/classroom.sqlite" seed fixtures/joint-narrow/00-seed.json
python3 -B -m roofdamper --db "$work/classroom.sqlite" joint fixtures/joint-narrow/01-step.json
python3 -B -m roofdamper --db "$work/classroom.sqlite" joint fixtures/joint-narrow/02-tune.json
python3 -B -m roofdamper --db "$work/classroom.sqlite" show joint-narrow --version 1
python3 -B -m roofdamper --db "$work/classroom.sqlite" audit joint-narrow
python3 -B -m roofdamper demo
python3 -B -m roofdamper.verify
python3 -B -m unittest discover -s tests -v
```

`init` 可重复执行。每次 `seed` 或台架命令读取单个 JSON 对象。以下表中的字段均为必填，每种请求只允许表列字段。三个独立台架使用 `frame FILE`、`mount FILE` 和 `buffer FILE`，联合演练使用 `joint FILE`。

| 种子 `kind` | `scene`、`kind` 以外的字段 |
| --- | --- |
| `frame` | `x1 x2 v1 v2 limit1 limit2` |
| `mount` | `x2 v2 y vy k R state` |
| `buffer` | `k R e C H T ambient state` |
| `joint` | `x1 x2 v1 v2 limit1 limit2 y vy k R e C H T ambient state` |

初始版本和拍号为 0，调谐代次为 1，漏量为 0。种子状态为 `RUNNING` 或 `LOCKED`，有实体位移时种子须满足 `abs(y-x2)<=R`，锁住种子还须满足 `vy=v2`。`limit1` 和 `limit2` 为分层位移阈值。

| 事件 `op` | 命令 | `scene key expected_version op` 以外的字段 |
| --- | --- | --- |
| `step` | `frame`、`joint` | `tick a f1 f2` |
| `step` | `mount` | `tick force`（滑座外力） |
| `step` | `buffer` | `tick w ambient candidate_r candidate_w` |
| `lock` | `mount`、`joint` | 无 |
| `tune` | `mount`、`joint` | `expected_tune_generation new_k` |
| `service` | `buffer`、`joint` | 无 |
| `retest` | `joint` | `tick expected_tune_generation` |

例如 `fixtures/joint-narrow/00-seed.json` 和 `fixtures/joint-narrow/01-step.json` 可分别复制为以下两个请求。

```json
{"scene":"joint-narrow","kind":"joint","x1":0,"x2":0,"v1":0,"v2":0,"limit1":"3/4","limit2":"3/4","y":0,"vy":0,"k":1,"R":2,"e":"1/2","C":1,"H":18,"T":20,"ambient":20,"state":"RUNNING"}
```

```json
{"scene":"joint-narrow","key":"e1","expected_version":0,"op":"step","tick":1,"a":0,"f1":"-5/2","f2":"29/2"}
```

`fixtures/` 内每组从 `00-seed.json` 开始，按文件名顺序执行。`demo` 分别在临时数据库运行 12 组并核对回执、预期拒绝、历史复演和试振恢复。`verify` 使用克拉默法与独立的能量公式复算联合验收值，并对照正式入口的回执及其分录。

## 数值和同拍次序

每拍 1 s，横向坐标相对地基。长度为 m、速度 m/s、加速度 m/s²、力 N、冲量 N·s、能量 J、液量 mL、温度 °C。质量各 1 kg，接地及层间刚度各 1 N/m。物理输入为整数或 `p/q` 字符串，输入分母为正整数且至多 10000。位置、速度、外载、加速度绝对值至多 100。温度输入为 `[0,100]`，`k` 为 `[1,4]`、`e` 为 `[0,1]`，`R C H limit1 limit2` 为 `(0,100]`。计算和机器输出均为精确有理数。派生温度不截断。标识符长度 1–64，仅接受 ASCII 字母、数字、下划线、连字符。每场景上限 100 拍、500 个成功变更事件。

1. 读取旧态。`r=y-x2`，`w=vy-v2`。油温低于 21 时 `c=1`，其余为 `1/4`。取 `U=min(c*abs(w),abs(w)/2)`，`J=min(U,C)`，使屋面加、悬挂减同一有符号冲量。相对速度变化的耗能为 `(w²-w_after²)/4`。锁住续拍为 `OFF`，自由零速为 `IDLE`，`U>C` 为 `CAPPED`，其余为 `OPEN`。
2. 限流漏量增加 `1/4`，到 `1/4` 当拍先将两端速度取平均锁住，锁止损失为锁前 `w²/4`。维修只在锁态且有漏量时补回 `L`，保持 `L=S-B`。液路台架的事件 `ambient` 是本拍油浴环境温度，阀仍取旧油温。该台架的 `candidate_r` 和 `candidate_w` 是独立接触输入。
3. 施加 `F=(f1-a,f2-a,-a)`。弹性中点用 `(M+K/4)Δq=Mv+F/2-Kq/2` 精确消元，`v*=2Δq-v`。楼体台架省去悬挂两项；悬挂台架只保留滑座和副质量间弹簧。锁态合并屋面与悬挂质量及外力，维持冻结行程。各点外功按投影前的 `F_i Δq_i` 分开计入。
4. 自由态越过 `R`，或在 `R` 处且向外运动时，仅裁决一次碰撞。投影悬挂端到 `sign(r)R`。向外运动时将相对速度变为 `-e*w` 并保持两端合动量，内向或零速只投影。投影损失 `k*(r²-R²)/2`，反弹损失 `(w²-w_final²)/4`，两者和达到 `H` 则锁住。
5. 位移绝对值严格大于分层阈值才是 `OVER`。锁内换簧要求本代次，每次记录 `(new_k-k)*r_locked²/2`。解锁试振要求锁态、漏量为零、代次匹配，并施加固定载荷 `(a,f1,f2)=(0,-3/8,19/8)`。同拍无阀限、碰撞、自动锁止及楼层越界才通过。失败保留本拍实绩并复锁，回执保留 `TESTING` 和各项停机原因。
6. 油温更新为 `(T+ambient)/2+D_h`。每事件和累计机械账验证 `ΔE=W_external+W_t-D_h-D_proj-D_imp-D_l`。液路台架分别核对液压与接触阶段耗能。提交时同时写入原始请求、规范化请求、回执、分域快照及适用分录。

## 历史、重试和理由码

成功返回 `status=OK`。`show` 返回不可变种子、指定版本回执、快照与分录，`audit` 用同一领域规则从种子复演并报告首个差异的版本、实体和字段。省略 `--version` 则读取当前版本。`RETEST_FAILED` 是已提交的试振结论，拒绝则返回 `status=ERROR`。

| 理由码 | 含义 |
| --- | --- |
| `CLI_USAGE`、`BAD_FILE` | CLI 参数有误，或输入文件无法读取与解析 |
| `BAD_FIELDS`、`BAD_VALUE`、`BAD_ID` | 字段缺失、多余或重复，数值非法，或标识不合法 |
| `BAD_KIND`、`WRONG_KIND`、`BAD_OP` | 种子种类非法、命令与场景不同类、或动作不受支持 |
| `NOT_INITIALIZED`、`SCHEMA_VERSION`、`DB_ERROR` | 库缺少初始化、schema 不受支持或 SQLite 操作失败 |
| `NO_SCENE`、`NO_VERSION`、`SEED_CONFLICT` | 找不到场景或版本，或者同名种子配置不同 |
| `KEY_CONFLICT`、`VERSION_CONFLICT`、`TICK_ORDER` | 同键异请求、预期版本不符、推进拍号不连续 |
| `DB_BUSY`、`EVENT_LIMIT`、`TICK_LIMIT` | 数据库正忙、事件数上限、拍数上限 |
| `BAD_STATE`、`STALE_TUNE`、`SAME_K` | 状态不允许、刚度代次过期、刚度等于现值 |
| `NO_LEAK`、`NEEDS_SERVICE`、`RETEST_FAILED` | 无需补油、试振前需补油、试振已提交且未通过 |
| `INVARIANT`、`AUDIT_MISMATCH` | 运行时核账失败、历史证据与复演存在差异 |

同场景同键且规范化请求相同会返回原回执，先于版本、拍号和限额检查。一笔失败写入会回滚且不占键。`DB_BUSY` 或回执丢失可用原键重试。审计使用只读一致快照。

## 后续模型边界

1. 偏心安装与楼体平面扭转。
2. 多个独立副质量并联及各自锁止。
3. 循环加载下的非线性弹簧滞回。
4. 有限压缩行程的缓冲垫与持续接触。
5. 双油腔压差及阀门动态响应。
6. 油液、外壳与环境分节点传热。
7. 稀疏合成观测下的参数辨识及不可辨识报告。
8. 多段激励频带下的调谐选型与受约束对比。
