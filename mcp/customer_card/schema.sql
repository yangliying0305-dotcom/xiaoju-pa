-- 客户卡数据库（SQLite）。一个文件就是一个库。
-- 三块：CRM 商机（模拟，只读，字段照公司 CRM 的 crm_account_rent_intent）、客户卡（Agent 维护）、改动历史（能恢复）。

-- ① CRM 商机：模拟数据。真实接入后这张表不存在，改成调 CRM 接口；Agent 只读。
CREATE TABLE IF NOT EXISTS crm_rent_intent (
  id              TEXT PRIMARY KEY,   -- 商机号（真实是数字 intent_id）
  account_name    TEXT,               -- 客户姓名
  assistant_id    TEXT NOT NULL,      -- 商机租房顾问：决定这张卡归哪位顾问
  city_name       TEXT,               -- 租赁意向城市（真实是 city_id）
  school_name     TEXT,               -- 意向学校（真实是 school_id）
  degree          INTEGER,            -- 留学入学年级：2 本科 3 硕士 4 博士
  check_in_time   TEXT,               -- 预计入住时间
  budget_start    REAL,               -- 租赁预算下限
  budget_end      REAL,               -- 租赁预算上限
  budget_unit     TEXT,               -- 租赁预算单位：week / month
  budget_currency TEXT,               -- 租赁预算币种
  follow_status   INTEGER,            -- 跟进状态 1-9，见 FOLLOW_STATUS
  level           INTEGER,            -- 优先级
  remark          TEXT,               -- 租赁意向备注
  created_at      TEXT
);

-- ② 客户卡：每位客户每个字段一行，带原话、说话人、时间、确认状态。
CREATE TABLE IF NOT EXISTS card_field (
  intent_id   TEXT NOT NULL REFERENCES crm_rent_intent(id),
  field       TEXT NOT NULL,          -- 字段键，白名单见 server.py FIELDS
  value       TEXT NOT NULL,          -- 列表类字段（点名楼、拒绝过的）存 JSON 数组
  quote       TEXT,                   -- 原话
  speaker     TEXT NOT NULL,          -- 学生 / 家长 / 顾问 / 系统
  said_at     TEXT,                   -- 原话是什么时候说的
  status      TEXT NOT NULL,          -- 确认 / 待确认
  updated_at  TEXT NOT NULL,
  updated_by  TEXT NOT NULL,          -- agent / 顾问 / seed
  PRIMARY KEY (intent_id, field)
);

-- ③ 改动历史：每次写都留一行旧值和新值，顾问改错了能恢复。
CREATE TABLE IF NOT EXISTS card_history (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  intent_id   TEXT NOT NULL,
  field       TEXT NOT NULL,
  old_value   TEXT,
  new_value   TEXT NOT NULL,
  quote       TEXT,
  speaker     TEXT NOT NULL,
  reason      TEXT,
  changed_at  TEXT NOT NULL,
  changed_by  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_intent ON card_history(intent_id, id);

-- ④ 楼盘名单：守门靠它认出草稿里提到了哪栋楼（G2 点名楼、G3 拒绝项）。模拟数据 + 几个常见品牌。
CREATE TABLE IF NOT EXISTS building (
  name     TEXT PRIMARY KEY,
  city     TEXT,
  aliases  TEXT NOT NULL DEFAULT '[]'   -- JSON 数组：简称、中文叫法
);

-- ⑤ 草稿：Agent 交给顾问的话。只有拿着守门放行凭证才能进来。
CREATE TABLE IF NOT EXISTS draft (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  intent_id   TEXT NOT NULL,
  consultant  TEXT NOT NULL,
  text        TEXT NOT NULL,
  reason      TEXT,                     -- 为什么现在发、依据
  sources     TEXT NOT NULL DEFAULT '[]',-- JSON：[{fact, source, checked_at}]
  status      TEXT NOT NULL,            -- 待顾问确认 / 已发 / 作废 / 已过期
  created_at  TEXT NOT NULL,
  expires_at  TEXT,                     -- 引用的事实里最早过期的那个（G4）
  to_whom     TEXT NOT NULL DEFAULT '学生' -- 学生 / 家长 / 对接群
);

-- ⑥ 守门：每次检查都记一笔（放行或拦下、哪几条规则），放行时发一张一次性凭证。
CREATE TABLE IF NOT EXISTS gate_log (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  checked_at  TEXT NOT NULL,
  intent_id   TEXT,
  consultant  TEXT,
  passed      INTEGER NOT NULL,
  reasons     TEXT NOT NULL,            -- JSON：[[规则, 原因], ...]
  args_hash   TEXT NOT NULL,
  permit_used INTEGER NOT NULL DEFAULT 0
);

-- 草稿发给谁：学生 / 家长 / 对接群。对接群的问话走 G8，不占学生“每天一轮”。
-- （老库没有这一列：用 seed.py 重建，或 ALTER TABLE draft ADD COLUMN to_whom TEXT DEFAULT '学生'）

-- ⑦ 运行时小开关：now（把“现在”拨到某一刻）、in_chat（顾问正开着哪位学生的聊天）、mode（评测时定时器不自己跑）。
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

-- ⑧ 工具调用流水：每调一次记一行。
CREATE TABLE IF NOT EXISTS tool_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, server TEXT, tool TEXT, args TEXT, is_error INTEGER);

-- ===== 下面是“业务库”：本地用模拟数据代替真实系统。真实接入时，读的部分换成调各自的接口，表不存在。 =====

-- ⑨ CRM 商机的补充（模拟）：加微信日期、最后聊天、标记、材料、订单。只读。
CREATE TABLE IF NOT EXISTS crm_extra (
  intent_id TEXT PRIMARY KEY, wechat_added_at TEXT, last_chat_at TEXT,
  flags TEXT NOT NULL DEFAULT '[]',     -- JSON：退群 / 删好友 / 老生售后:退押金 / 老生售后:维修 / 外国号码 / 新商机
  materials TEXT,                        -- 如 "COE 2026-12-01 到"
  order_status TEXT, order_building TEXT, lease_end TEXT, note TEXT);

-- ⑩ 会话存档（模拟）：私聊、客户群、对接群、活动大群；语音已转文字。只读。
CREATE TABLE IF NOT EXISTS chat_msg (
  id INTEGER PRIMARY KEY AUTOINCREMENT, intent_id TEXT, channel TEXT NOT NULL DEFAULT '私聊',
  group_name TEXT, role TEXT NOT NULL,   -- 学生 / 家长 / 顾问 / 主管 / 销代 / 公寓 / BD / 运营
  name TEXT, sent_at TEXT NOT NULL, kind TEXT NOT NULL DEFAULT '文字', text TEXT);
CREATE INDEX IF NOT EXISTS idx_chat_intent ON chat_msg(intent_id, sent_at);

-- ⑪ 城市情报库（模拟）：流水线抽好的事实。只读。
CREATE TABLE IF NOT EXISTS intel (
  id INTEGER PRIMARY KEY AUTOINCREMENT, city TEXT, building TEXT,
  kind TEXT NOT NULL,                    -- 活动 / 房态 / 新房 / 涨价 / 楼盘事实
  fact TEXT NOT NULL, amount TEXT,       -- amount：活动金额里的数字，守门用它认“没确认的金额”
  source TEXT, source_time TEXT,
  status TEXT NOT NULL DEFAULT '已确认', -- 已确认 / 待确认
  expires_at TEXT);                      -- 保质期到什么时候

-- ⑫ 公寓官网（模拟）：browse_apartment_site 读这里，当作“现在打开官网看到的”。error 非空 = 打不开。
CREATE TABLE IF NOT EXISTS site_snapshot (
  building TEXT, room_type TEXT, move_in TEXT, left_count INTEGER, price TEXT, error TEXT, note TEXT);

-- ⑬ 网盘房态表（模拟）：房号、朝向、男女生层。只读。
CREATE TABLE IF NOT EXISTS room_sheet (
  building TEXT, room_no TEXT, room_type TEXT, floor_note TEXT, orientation TEXT, status TEXT, updated_at TEXT);

-- ⑭ 查房字典（模拟）：每家怎么查、多久算新鲜、怎么申请。只读。
CREATE TABLE IF NOT EXISTS lookup_dict (
  building TEXT PRIMARY KEY, how TEXT, freshness TEXT, apply TEXT, materials TEXT, contact TEXT, note TEXT);

-- ⑮ 盯房表：助理挂、暂停、撤。
CREATE TABLE IF NOT EXISTS room_watch (
  id INTEGER PRIMARY KEY AUTOINCREMENT, intent_id TEXT NOT NULL, consultant TEXT NOT NULL,
  building TEXT NOT NULL, room_type TEXT, move_in TEXT, price_cap TEXT, until TEXT,
  quote TEXT, said_at TEXT, status TEXT NOT NULL,   -- 在盯 / 命中·暂停 / 已撤
  reason TEXT, updated_at TEXT);

-- ⑯ 顾问个人记忆和设置。
CREATE TABLE IF NOT EXISTS personal_memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT, consultant TEXT NOT NULL, text TEXT NOT NULL,
  quote TEXT, created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT 'agent');
CREATE TABLE IF NOT EXISTS setting (consultant TEXT, key TEXT, value TEXT, PRIMARY KEY (consultant, key));
CREATE TABLE IF NOT EXISTS region_memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT, consultant TEXT, city TEXT, text TEXT, status TEXT, created_at TEXT);

-- ⑰ 助理交出去等别人处理的两样：房态快照（给情报流水线）、CRM 状态建议（等顾问确认）。
CREATE TABLE IF NOT EXISTS room_snapshot (
  id INTEGER PRIMARY KEY AUTOINCREMENT, consultant TEXT, building TEXT, room_type TEXT, move_in TEXT,
  left_count TEXT, price TEXT, source TEXT, checked_at TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS crm_suggestion (
  id INTEGER PRIMARY KEY AUTOINCREMENT, intent_id TEXT, consultant TEXT, to_status TEXT, quote TEXT,
  reason TEXT, status TEXT NOT NULL DEFAULT '待顾问确认', created_at TEXT);

-- ⑱ 决定记录：每个“说不说”的决定一行，包括决定不说的。
CREATE TABLE IF NOT EXISTS decision_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, consultant TEXT NOT NULL, intent_id TEXT,
  event TEXT,                            -- 是哪件事触发的
  wanted TEXT,                           -- 助理想怎么处理：即时提醒 / 进早报 / 侧边栏 / 不说
  final TEXT NOT NULL,                   -- 发件箱规则之后的最终去向
  label TEXT, reason TEXT,               -- 助理写的为什么
  rule_note TEXT,                        -- 发件箱规则改了去向时写原因
  created_by TEXT NOT NULL DEFAULT 'agent');

-- ⑲ 发件箱：给顾问的东西都先进这里，由规则决定现在推、排队进早报、放侧边栏，还是等勿扰结束。
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, consultant TEXT NOT NULL,
  kind TEXT NOT NULL,                    -- 即时 / 早报条目 / 侧边栏 / 早报卡 / 回复
  label TEXT, intent_id TEXT, title TEXT, body TEXT,
  status TEXT NOT NULL,                  -- 已推送 / 排队 / 等到点 / 侧边栏 / 已出早报 / 已停
  deliver_at TEXT, decision_id INTEGER, created_by TEXT NOT NULL DEFAULT 'agent');

-- ⑳ 风险停推：某位客户命中风险后，停掉他的回访和推荐，直到顾问解除。
CREATE TABLE IF NOT EXISTS customer_hold (intent_id TEXT PRIMARY KEY, reason TEXT, since TEXT);

-- ㉑ 收件箱：所有要叫醒助理的事先进这张表，一件一件处理；同一件事（dedupe_key 相同）只进一次。
--    同一位学生连着发的几条合成一轮：并进去的那几条 status=已处理、run_status=已并入、result=领头那条的 id。
CREATE TABLE IF NOT EXISTS inbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, consultant TEXT NOT NULL, kind TEXT NOT NULL,
  intent_id TEXT, payload TEXT NOT NULL, dedupe_key TEXT UNIQUE, created_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT '待处理', -- 待处理 / 处理中 / 已处理 / 失败
  started_at TEXT, finished_at TEXT, run_status TEXT, result TEXT, usage TEXT);

-- ㉒ 跟进定时器：助理给自己定的“到某天再看看这个人”，到点变成收件箱里的一件事。
CREATE TABLE IF NOT EXISTS timer (
  id INTEGER PRIMARY KEY AUTOINCREMENT, consultant TEXT NOT NULL, intent_id TEXT, due_at TEXT NOT NULL,
  why TEXT NOT NULL, status TEXT NOT NULL DEFAULT '等待', created_at TEXT, created_by TEXT NOT NULL DEFAULT 'agent');
