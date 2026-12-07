# Project Veritas 業務邏輯與計算規則審計

> 審計日期：2026-12-02  
> 審計對象：最初審計時的工作區程式碼；第 8.3 節記錄後續依審計結果完成的修復與複驗。  
> 設計基準：[Project Veritas Design v1.1 白皮書](https://github.com/JeffBZhao/Project-Veritas-Design)，並參照本倉庫的 `README.md`、`IMPLEMENTATION_STATUS.md`。  
> 重要限制：審計開始時，模型、視圖、模板、設定與測試等多個核心檔案已有未提交變更。第 1–8.2 節保留修復前的審計發現；目前修復狀態以第 8.3 節為準。上游服務、資料庫鎖在生產後端的併發行為、瀏覽器 CDN 行為及真實身份均未作生產環境驗證。

## 0. 審計方法與名詞

- 逐讀 `topics/models.py`、`topics/views/`、`topics/ai_utils.py`、`topics/management/commands/`、議題/法院/邏輯圖譜模板、表單與 URL 路由；以現有 README、實施狀態文件及白皮書作差異對照。
- `scripts/verify_logic_z3.py` 會呼叫目前實際的 `_propagate_node_status()` 和 `build_argument_graph()`，其餘約束依本文引用的程式分支建模。`SAT` 代表存在符合約束的狀態或反例；`UNSAT` 代表該反例不能成立。求解結果只覆蓋腳本列出的規則，不能替代併發、資料庫、AI 服務或瀏覽器整合測試。
- `AP` 是 `UserProfile.daily_ap` 的當前餘額；「每日」恢復由日期變化觸發，並非排程器逐日結算。

## 1. AP（精力值）與信譽分

### 1.1 初始值及每日恢復

來源：`topics/models.py` 的 `UserProfile`、`refresh_ap_if_needed()`；`topics/views/users.py` 的 `signup()`、`get_and_refresh_profile()`。

| 狀態 | 新帳號初始值 | 日期前進後首次載入時的 AP |
|---|---:|---|
| 所有新帳號 | 信譽 50、AP 10、AI 計數 0、未認證 | 依當日認證狀態及信譽分套用下列規則 |
| 未認證 `UNVERIFIED` | 註冊當日仍有 AP 10 | 固定重設為 5 |
| 已認證、信譽 `r >= 50` | — | `min(10 + int((r - 50) / 10), 20)` |
| 已認證、信譽 `r < 50` | — | `max(10 - int((50 - r) / 10), 3)` |

- 高信譽支線每增加完整 10 分才增加 1 AP：50–<60 得 10，60–<70 得 11，依此類推；信譽達 150 時封頂 20。
- 低信譽支線以完整 10 分為單位扣減；`r=40` 時為 9 AP，信譽再低仍有 3 AP 下限。
- 只有 `last_active_date < 今天` 才重設一次，並直接把日期改為今天。離線多日不會累積多日 AP；要到帳號下一次經由 `get_and_refresh_profile()` 使用頁面/端點時才重設。
- 20 是「每日恢復公式」的上限，不是 AP 餘額的全域上限：陪審獎勵、無罪退款及認證都可把餘額推過 20。`daily_ap` 欄位本身沒有上下界檢查。
- 修復前 `refresh_ap_if_needed()` 未重設 `daily_ai_count`；修復後跨日 AP 刷新會同步將 AI 計數清零。

### 1.2 各行為的 AP 成本／獎勵

來源：`topics/views/core.py` 的 `create_topic()`、`topic_detail()`、`vote()`、`activate_topic()`；`topics/views/court.py` 的 `submit_motion()`、`appeal_topic()`、`jury_vote()`、`settle_trial()`。

| 行為 | AP 變化 | 實際條件／備註 |
|---|---:|---|
| 發起新議題 | -5 | `create_topic()` 先檢查 `daily_ap >= 5`。正常提交與強制提交都扣除。新議題 `upvotes=1` 並建立作者自己的 `VoteRecord`。 |
| 對議題新增論點 | 一般支持／反駁 -2；`EXTENSION` -5 | 在議題詳情 POST；僅 `ARGUMENT` 狀態會被阻止，`FROZEN` 或 `DISPROVEN` 狀態沒有同等的發言狀態攔截。 |
| 把論據升級為獨立議題 | -3 | `activate_topic()`。更新原論據為 `ACTIVE`，並建立一條新論據；此路徑呼叫 AI 診斷但不檢查或增加每日 AI 計數。 |
| 投票支持 | -1 | 每個帳號每個 Topic 只能有一筆 `VoteRecord`；不能投自己的 Topic；僅 `vote_type == 'up'` 會執行。沒有撤票或 AP 退款路徑。 |
| 提交程序性動議／舉報 | -2 | 必須 Demo 認證、信譽至少 40、AP 至少 2；同帳號同議題同 `motion_type` 不能重複。 |
| 凍結後由作者申訴 | -5 | 必須 Demo 認證、本人為作者、議題為 `FROZEN`、AP 至少 5。視圖不檢查申訴文字非空；模板的 `required` 只是瀏覽器端限制。 |
| 陪審投票 | +2 | `jury_vote()` 接受有效票後直接加 2；修復後只有案件仍為 `RECRUITING` 且當日票數少於 3 時接受。 |
| 無罪結案 | 作者 +5 | `settle_trial()` 退還 AP，沒有檢查上限。 |

「引用既有論據」在白皮書中是零成本／低成本的重用策略；目前一般討論表單會新建 `Topic`，成本為 2 或 5 AP，沒有一條明確的零成本「引用既有內容」行為。另有一條升級路徑固定扣 3 AP。

### 1.3 信譽分增減及其守恆邊界

來源：`topics/views/core.py` 的 `vote()`；`topics/views/court.py` 的 `submit_motion()`、`settle_trial()`；`topics/views/users.py` 的 `verify_demo_account()`。

| 事件 | 信譽變化 |
|---|---:|
| 新帳號 | 50 |
| 他人支持一個 Topic | 該 Topic 作者 +0.1；每人每 Topic 只能支持一次 |
| Topic 達凍結門檻 | 作者 -10，一次；寫入 -10 `ReputationLog` |
| 有罪結案 | 所有曾投該 Topic 的非作者帳號各 -1；該 Topic 每筆 `MotionRecord` 的提交者各 +1 |
| 無罪結案 | 作者 +10；每筆 `MotionRecord` 的提交者各 -5；刪除作者該 Topic 對應的 -10 記錄 |
| Demo 認證／再次提交認證 | `max(現有信譽, 50)` |

- 無分數上下限；處罰可使信譽低於 0，外部點讚與結案獎懲可使分數持續增加。
- 認證端點只要求登入並勾選 `agree_demo_terms == 'on'`；它不檢查原本是否已認證，也沒有外部身份憑證。任何信譽低於 50 的既有帳號可重送表單，直接恢復到 50，同時把 AP 提升至至少 10。信譽不足 40 的程序性動議限制因此能被使用者自行繞過。
- 有罪的 +1 是按 `MotionRecord` 筆數而非唯一提交者計算；同一人可以因多種動議類型得到多次 +1。無罪的 -5 亦按動議筆數重複計算。
- `VoteRecord` 沒有票種欄位；目前是「支持」記錄。`Topic.downvotes` 可由資料、管理介面或示範資料填入，但一般投票視圖沒有增加它的操作。
- 信譽低於 40 僅限制正式動議；一般發文、投票沒有同一分數門檻。認證、信譽、AP 的實際分支見第 2 節。

## 2. 實人認證、權限分層與流程狀態

來源：`topics/models.py` 的 `UserProfile`；`topics/views/users.py` 的 `get_and_refresh_profile()`、`verify_demo_account()`；`topics/views/core.py`、`topics/views/court.py`；`topics/urls.py`。

### 2.1 實際認證方式

- 模型只有 `UNVERIFIED` 和 `DEMO_VERIFIED` 兩種選項。新帳號預設未認證；`is_demo_verified` 只是檢查狀態字串是否等於 `DEMO_VERIFIED`。
- 登入使用者 POST 至 `verify_demo_account()`，勾選同意聲明即可被設為 `DEMO_VERIFIED`，寫入同意布林值及時間戳，信譽至少 50、AP 至少 10。沒有 World ID、零知識證明、KYC、第三方 token 或反重複身份雜湊。
- 未認證帳號仍可建立議題、發論點、投票；主要被限制的是動議、申訴、陪審及公眾覆核。AI 配額也沒有依認證等級區分。

### 2.2 重要操作的伺服器端限制

| 操作 | 伺服器端條件 |
|---|---|
| 建立 Topic、啟用 ARGUMENT、投票 | 需要登入；沒有 Demo 認證或最低信譽門檻。AP 成本見第 1 節。 |
| 新增討論論點 | `topic_detail()` 僅在 POST 時手動檢查登入；`ARGUMENT` 目標被要求先升級，其餘狀態沒有完整封鎖。 |
| 提交動議 | `submit_motion()` 視圖內要求 POST、Demo 認證、信譽 `>=40`、AP `>=2`；已凍結／已證偽／已獲無罪的議題不可再舉報；每帳號每議題每類一次。作者本人並未被禁止對自己的議題提交動議。但此視圖沒有登記在 `topics/urls.py`；模板提交到 `/court/topic/<id>/motion/<type>/`，該路徑也不存在，因此目前一般網站使用者無法透過此流程提交動議。 |
| 申訴 | POST、Demo 認證、本人為作者、議題 `FROZEN`、AP `>=5`；不另設最低信譽。 |
| 進入法院／取得陪審票 | Demo 認證；UI/抽選端採信譽規則，抽選池固定信譽 `>=60`；每日票數限制見第 4 節。 |
| 對判決作公眾覆核 | POST、Demo 認證、案件 `CONCLUDED`、不是作者／任何動議提交者／該案陪審員、且此前未對該案表態。 |
| 建立長文 AI 分析 | `logic_lab_form`、`logic_lab_api` 需要登入；每帳號計數上限名義上 10。 |
| 查看長文分析 | 公開報告可供任何訪客查看；非公開報告只有提交者可查看。 |
| 公開長文分析 | 登入且為提交者；視圖未限制 HTTP 方法，亦無撤回公開的路徑。 |

補充：

- `review_trial()` 以 `review_type == 'fair'` 作為「認同」；任何其他路徑字串都會被記成質疑／不公允，不只預期的 `unfair`。
- 修復前 `court_index()` 的 `can_judge` 未包含 Demo 認證；修復後頁面資格同時要求 Demo 認證及達到共用動態信譽門檻。
- 改暱稱的伺服器端限制為兩次修改至少相隔 30 天；只是個人資料規則，與裁決權無關。

### 2.3 Topic 與 Trial 狀態轉換

來源：`topics/models.py` 的 `Topic.check_freeze_condition()`、`JuryTrial`；`topics/views/core.py` 的 `create_topic()`、`topic_detail()`、`activate_topic()`；`topics/views/court.py` 的 `submit_motion()`、`appeal_topic()`、`jury_vote()`、`settle_trial()`。

- 新議題建立為 `ACTIVE`；一般新論點為 `ARGUMENT`；`EXTENSION` 論點建立為 `ACTIVE`。建立時 `upvotes=1`，並為作者建立 `VoteRecord`。
- `ARGUMENT` 可以由任何登入者支付 3 AP 啟用；原 Topic 轉 `ACTIVE`，upvotes 再 +1，啟用者取得一筆 `VoteRecord`，並建立新的論據及關聯。
- 五種已知動議計數器總和 `>=5` 時，議題變成 `FROZEN`，作者信譽 -10。系統不會因此自動建立 Trial；作者必須申訴才建立 `RECRUITING` 案件。
- Trial 模型列出 `RECRUITING`、`DELIBERATING`、`CONCLUDED`；視圖會建立 `RECRUITING`，投票達 quorum 後直接 `CONCLUDED`，未見流程把案件改成 `DELIBERATING`。
- 有罪結果：Topic 變成 `DISPROVEN`，支持該 Topic 的投票者扣分，動議提交者加分。
- 無罪結果：Topic 回到 `ACTIVE`，五類動議計數器歸零，作者 +10 信譽及 +5 AP，動議提交者每筆 -5 信譽。

## 3. 議題投票、熱度、進度條與共識狀態

來源：`topics/views/core.py` 的 `index()`、`tag_feed()`、`topic_detail()`；`topics/views/analysis.py` 的 `_topic_consensus_state()`、`_build_node_topic_states()`；`topics/templates/topics/includes/_topic_header.html`、`_argument_cards.html`、`analysis_detail.html`。

### 3.1 議題支持／反對與熱度

- `Relation` 將論據 Topic 連到目標 Topic，類型為 `SUPPORT`、`OPPOSE`、`EXTENSION`。一張論據卡片的票數是其 `source.upvotes`；作者建立論據時已有 1 票。
- 詳情頁彙總目標議題的 incoming links：  
  `support_votes = Σ(支持論據的 source.upvotes)`  
  `oppose_votes = Σ(反對論據的 source.upvotes)`  
  `total_votes = support_votes + oppose_votes`。  
  `EXTENSION` 不進這兩個總和。
- 詳情頁及首頁百分比：若總數非零，`support_percentage = round(support_votes * 100 / total_votes)`，`oppose_percentage = 100 - support_percentage`；總數為 0 時兩者都是 0。因此取整後兩者合計 100；零樣本不顯示任何比例。
- 熱門首頁只列當前語言的 `ACTIVE`／`FROZEN` Topic，熱度 `heat_score = total_support + total_oppose`，按熱度遞減、建立時間遞減排序，每頁 10 項。直接投給目標 Topic 的 `VoteRecord` 不直接加進這個熱度值；透過 incoming 支持／反對論據的 upvotes 才算。
- 標籤頁預設按同一套 incoming 支持／反對分數排序；`sort=date` 才改按新到舊；每頁 15 項。標籤熱度只計 `ACTIVE`／`FROZEN` 議題，首頁最多取 12 個熱門標籤。
- 「最新」列表按時間排序，沒有排除 `ARGUMENT`、凍結或已證偽狀態。熱門列表才有 `ACTIVE`／`FROZEN` 篩選。
- 議題網路視覺化用 `min(max(12, upvotes*1.5+8),45)` 算非根節點尺寸；根節點不用此尺寸；探索深度最多 2 層。這是顯示大小，不是投票權重。
- `_argument_cards.html` 顯示的 `total_support_score`、`total_oppose_score` 在 `Topic` 模型中沒有欄位，詳情視圖也沒有替論據來源加上這兩個 annotation；因此卡片中的迷你支持率及 `x vs y` 不是由目前後端提供的計算值。

### 3.2 論證圖節點的社群狀態

`_topic_consensus_state()` 使用另一套資料，並非上面的 Relation 總票數：

1. `support_votes` 是 `VoteRecord` 中非作者的票數；
2. `oppose_votes` 取 `Topic.downvotes`；
3. 先檢查狀態：`DISPROVEN → FALSE`，`FROZEN → UNKNOWN`；
4. 否則支持票較多為 `TRUE`，反對票較多為 `FALSE`，相等（含零票）為 `UNKNOWN`；
5. 顯示支持比例為 `round(support*100/(support+oppose))`，零總票時為 0。

一般投票端點只處理支持票，沒有更新 `downvotes` 的路徑；示範資料或管理操作仍可寫入 downvotes。因此普通互動中反對票常為 0，而 Relation 上大量「反對論據」不會反映在這個共識狀態。此邏輯沒有最小樣本數、信心區間或超過某個百分比的門檻；一張非作者支持票即可在 Topic 非凍結／未證偽時令其 `TRUE`。

### 3.3 長文 DAG 與狀態傳播

- 報告頁不再呈現線性論證摘要；完整論證結構以 DAG 圖譜為準，避免摘要文字丟失多個 AND/OR 群組的語義。
- `topics/ai_utils.py::_propagate_node_status()` 會把缺失或無效狀態正規化成 `UNKNOWN`；空子節點集合回傳 `UNKNOWN`。對非空集合：

| 輸入狀態 | AND | OR |
|---|---|---|
| 有任一 `FALSE` | `FALSE` | 視其他項而定 |
| 全部 `TRUE` | `TRUE` | `TRUE` |
| 沒有 `FALSE` 且至少一個 `UNKNOWN` | `UNKNOWN` | 若有 `TRUE` 則 `TRUE`，否則 `UNKNOWN` |
| 全部 `FALSE` | `FALSE` | `FALSE` |

在「兩個輸入」的 9 種組合上，驗證腳本確認此 helper 的 AND/OR 結果與 Kleene 強三值邏輯相符。
- 但 `build_argument_graph()` 實際聚合時，對每個節點讀取「它自己的 relation_type」，再把「它的子節點」送入該 gate。白皮書／AI 提示所定義的 relation_type 是子節點如何支撐其 parent；同一 parent 下的兄弟節點才是一個 AND/OR 支撐群。故實作方向不一致：父節點 `NONE` 不會匯總其 AND 子節點；葉前提若標為 AND/OR，空子節點會把 AI 原本的 TRUE/FALSE 覆寫成 UNKNOWN。另只按輸入順序單次處理，沒有拓撲排序或變更後重算。
- `analysis_detail.html` 的 JS 是「向上熔斷」的布林失敗判定，不是完整三值狀態傳播：AND 群組任一節點失敗即熔斷；OR 群組須全部節點失敗才熔斷；群組全 TRUE 時連線標為 supported。但父節點不會由此推得 TRUE，只在繼承失敗時顯示 FALSE，否則沿用該父節點自己的 `topicStates`（可能仍是 UNKNOWN）。
- 舉例：父節點本身狀態 UNKNOWN、OR 前提是 `TRUE` 與 `UNKNOWN` 時，Kleene 結果應為 TRUE；目前 JS 的失敗判定不熔斷，父節點仍顯示 UNKNOWN。AND(TRUE, TRUE) 也不會把父節點更新成 TRUE。這是漏傳「成立」狀態，不是 AND/OR 的失敗條件寫反。
- JS 對遞迴節點使用 `activeNodes`、對圖走訪使用已訪集合，因此這些特定遞迴／聚焦路徑有終止保護；但後端沒有拒絕環路。環路會保留在 DAG JSON，遞迴層級以 `seen` 回傳 0 作有限退讓，並不代表圖是拓撲有效的。缺失 parent id 也會保留、被算成孤立層級，前端因 parent 不存在而不畫連線。ELK 對循環圖的實際處理屬外部瀏覽器行為，本文未宣稱其必定死循環。

## 4. 陪審團抽選、投票、回避與複核

來源：`topics/views/court.py` 的 `get_jury_threshold()`、`submit_motion()`、`appeal_topic()`、`court_index()`、`review_trial()`、`court_assign()`、`jury_vote()`、`settle_trial()`；`topics/models.py` 的 `get_eligible_jurors()`、`select_random_jurors()`、Trial 相關模型；法院模板。

### 4.1 凍結、進入法院及抽選門檻

- 五類動議為 `fallacy`、`ambiguous`、`inflammatory`、`duplicate`、`false_evidence`。計數器總和達 5 凍結。修復後模板所用 `/court/topic/<id>/motion/<type>/` 路由已註冊；視圖會拒絕非法類型及作者對自己議題的動議，兩者不扣 AP、不建立 `MotionRecord`。
- 修復前動議視圖未掛路由；`check_freeze_condition()` 因而在一般網頁操作中不可達。此路由缺陷已修復，作者申訴後開啟案件的既有流程現在可由動議與凍結流程到達。
- 只有 `DEMO_VERIFIED` 且信譽 `>=40` 的非作者帳號可提交合法動議。不同動議類型可由同一人對同一議題分別提交。凍結或已證偽、或已判無罪的議題不能再提動議。
- 申訴限 Demo 認證的作者本人，議題必須 `FROZEN` 且 AP `>=5`。成功時用 `get_or_create()` 建立預設 `required_jurors=7` 的 `RECRUITING` 案件。
- 法院頁動態門檻：令用戶數為 N；N=0 時門檻 60；否則排序信譽由高至低，索引 `max(0, int(0.3*N)-1)` 取值 `rank_score`，動態門檻為 `max(50.1, rank_score)`；若讀取索引時資料列已減少則回退 60。
- 修復前 UI 的條件為 `reputation >= 60 OR (reputation >= dynamic_threshold AND reputation > 50)`，而抽選池固定要求 60。修復後 UI 與 `get_eligible_jurors()` 共用同一 `get_jury_threshold()`，資格條件一致為 Demo 認證且 `reputation >= dynamic_threshold`；冗餘的 `reputation > 50` 已移除。
- 小樣本 N=1、2、3 時索引都被夾到 0，即以最高分用戶作動態門檻；「前 30%」在這些樣本上不是整數意義的 30% 人數。分數同值也會使門檻涵蓋超過目標人數。

### 4.2 候選池排除條件、抽選及每日履職

抽選候選人必須同時符合：

1. `DEMO_VERIFIED`、信譽至少達共用動態門檻 `get_jury_threshold()`；
2. 不是被審議題作者；
3. 不是該題任何 `MotionRecord` 提交者；
4. 不是曾對同議題 Trial 投票的陪審員；
5. 最近 30 天沒有任何 `ReputationLog.amount < 0`（不是程式註解所說的「significant」負面變更；任何負值都排除）；
6. 今日該帳號 `JuryVote` 少於 3 筆。

抽選預設需 7 名；若候選池小於 quorum，寫 `assignment_failed` audit log 並回傳 `(None, [])`，沒有降低 quorum、候補、超時或人工補位邏輯，案件會留在 `RECRUITING`，無人能投票。

- 從足夠大的候選池以 `secrets.SystemRandom().sample()` 抽選。
- 反串通判定：兩名候選人在 180 天內共同投票的案件達 3 件即視為有風險；最多重抽 20 次。20 次仍失敗時回退為不過濾的隨機抽選，因此不是絕對排除。
- `CaseAssignment` 記錄候選池大小、所選 ID、hash 等。`hash_seed` 是在選完人後新建 UUID，再和所選 ID 一起雜湊；原始亂數來源並未保存，不能據此重演抽選。`CaseAuditLog` 的 payload 直接包含所選 profile ID，hash 也不是以前一事件為基礎的鏈式雜湊。
- 修復前 `jury_vote()` 未重查當日票數或案件狀態；修復後端點在 atomic transaction 中鎖定 Trial 與陪審員 Profile，拒絕非 `RECRUITING` 案件並重新檢查當日已投票數 `<3`。成功票仍 +2 AP，單一請求流程最多每日 +6 AP。生產資料庫的鎖語義尚未以併發測試驗證。
- 陪審投票每案每人唯一；意見截至 500 字。票數達 `required_jurors` 就結案。無罪只在 `guilty_votes > innocent_votes` 為假時發生，所以平票走無罪分支。預設 quorum 為 7，恰好 7 票不會平票；偶數 quorum 或其他資料狀態則可能。
- `JuryTrial.status='DELIBERATING'` 未見被設定。修復後非 `RECRUITING` 狀態的案件不能從投票端點再次投票或觸發 `settle_trial()`。

### 4.3 結案獎懲、回避、公眾覆核

- 有罪：Topic 設為 `DISPROVEN`；每一筆非作者 `VoteRecord` 對該題扣其帳號 1 信譽；每筆動議紀錄讓其提交者加 1；作者保留凍結時已扣的 10 分。
- 無罪：Topic 設為 `ACTIVE` 並清零五種動議計數器；作者 +10 信譽、+5 AP；每筆動議紀錄提交者 -5 信譽；刪除該作者該題的 -10 `ReputationLog`。
- 初審回避：公開覆核的 UI 以作者、所有動議提交者、所有陪審員計算 `user_is_involved`；後端 `review_trial()` 再次拒絕作者、任一動議者及該案任何陪審員。求解器對「已符合覆核資格且同時屬於任一利益相關者」得到 UNSAT，這三類角色無法透過該端點成功寫入覆核。
- 覆核還要求 Demo 認證、案件已結案、每人每案只能一筆；沒有 minimum sample 或比率門檻，不改判決也不觸發再審。
- 白皮書提出「質疑顯著超過認同（達到設定倍數）」時的更高層級復審；目前 `TrialReview` 只記錄認同／質疑。法院列表可按覆核總數排序熱度，沒有計算倍數或建立復審流程。`CaseReviewTrigger`、`CaseChallenge`、`JurorEligibility` 雖有模型及管理介面，未見用戶端流程使用它們。

### 4.4 `court_index.html`「/ 3」前數字消失

修復前模板把變數名稱寫成 `add` filter 的字面字串，因而漏顯數字。修復後 `court_index()` 傳入 `remaining_hearings=max(0, 3-today_votes)`；建立議題及議題詳情視圖傳入 `remaining_ai_quota=max(0, 10-profile.daily_ai_count)`，模板直接顯示這兩個值。

## 5. AI 守門人、查重、蟲洞與 DAG 熔斷

來源：`topics/ai_utils.py`、`topics/views/core.py`、`topics/views/analysis.py`、`topics/management/commands/find_wormholes.py`、`update_embeddings.py`、相關模板。

### 5.1 AI 診斷與每日配額

- 一般診斷與長文分析均使用 `AI_LIMIT_PER_DAY = 10`；超過／達到 10 時拒絕新的計數型分析。畫面剩餘數按 `max(0, 10-daily_ai_count)` 算。
- 會增加計數的路徑：一般論點診斷、建立議題診斷、`logic_lab_api`。`activate_topic()` 會呼叫 `analyze_content()`，但不查配額也不增加計數。
- 以 `force_submit=true` 重送警告表單會跳過配額檢查和診斷計數；仍按正常發文成本扣 AP。
- 修復前 `daily_ai_count` 到 10 次後不會按日重設；修復後跨日 AP 刷新會清零，次日可重新使用配額。
- 配額對未認證與已認證都相同，並非白皮書的認證分層配額。
- OpenAI key 不存在時，短文診斷回傳「有效、獨立、沒有情緒／謬誤」的預設結果；長文解析回傳一個 UNKNOWN 節點。API 例外時短文診斷回傳警告結果；使用者仍可強制發布。

### 5.2 相似度與蟲洞門檻

- cosine similarity 為 `dot(v1,v2)/(norm(v1)*norm(v2))`。
- 新 Topic／論點查重：`find_similar_topics()` 預設門檻 0.85，只比對同語言、狀態 `ACTIVE` 且有 embedding 的 Topic；達到門檻即列為相似，結果以百分比四捨五入至 1 位小數、由高到低排序。法院歷史相似提示把門檻改為 0.80，頁面最多展示前三筆。
- 長文節點配 Topic：`match_argument_nodes_to_topics()` 只比對同語言的 `ACTIVE`、`FROZEN`、`DISPROVEN` Topic，只替尚未匹配的節點找最高分項；預設門檻 0.46。文字先去空白及大小寫正規化；長度至少 8 的互含子字串直接給 1.0，否則用英文詞／中文二字詞重疊計 `overlap/sqrt(token_count_a*token_count_b)`，重疊少於 2 直接為 0。
- `find_wormholes` 命令只考慮帶 embedding 的 `ACTIVE`／`FROZEN` Topic；將支持與反對論據 upvotes 相加作熱度，要求 `heat >= 50`，再比對 `zh-hant` 與 `en` 跨語言向量，cosine `>=0.85` 即建立／更新 WormholeLink。檔案註解提到開發時門檻為 0，但實際常數是 50。
- 蟲洞結果用 `round(similarity*100,1)` 保存；Topic 詳情只取第一筆相關蟲洞。此命令是成對雙迴圈，沒有建立超時／品質校準或樣本置信判定。
- `update_embeddings` 只找 embedding 為 NULL 或空字串的 Topic，逐筆請求向量、成功保存並 sleep 0.5 秒；沒有補向量 API 的每日用戶配額概念。

### 5.3 熔斷圖、環路與孤立節點

- 節點狀態合法值為 `TRUE`、`FALSE`、`UNKNOWN`；未知輸入正規化為 `UNKNOWN`。AI prompt 要求根節點 level 0，子層逐級加一；`AND` 同組全部成立才支持，`OR` 任一成立即可，不同 group 是替代路徑。
- 後端 helper 的局部 AND/OR 真值表符合 Kleene 強三值邏輯。修復後 normalizer 保留葉節點狀態，按子節點的兄弟 `group_id` 和 AND/OR 關係先算各支援群，再將不同群組作 OR 匯總到父節點。
- 修復後 normalizer 把不存在的 `parent_id` 設為 `None`，並確定性斷開發現的環路邊；重複節點 ID 只保留第一筆，因此輸出 parent 關係無環且引用均指向輸出節點。沒有強制單一根節點或驗證完整的 group 結構。
- `resolve_level()` 的 visited set、前端失敗遞迴的 active set，以及聚焦走訪的 visited set，可避免這幾個已讀路徑因循環反覆遞迴；前端仍只傳播 FALSE，沒有補上 TRUE 的三值向上傳播。外部 ELK 若失敗，頁面會顯示 layout failed；未作真實瀏覽器／CDN 故障測試。
- Topic 詳情的另一張知識圖只走 incoming links 到深度 2，並用已加入節點集合避免重複走訪；`EXTENSION` outgoing links 和 Wormhole 連結不在該 BFS 遍歷中。

### 5.4 證據等級及 AI 輸出限制

- `Topic.EVIDENCE_CHOICES` 為 0「無外部證據」、1「單一來源／截圖／自媒體」、2「主流媒體／完整影片／官方通報」、3「交叉驗證／學術論文／一手數據」。沒有來源 URL 時，建立議題、發論點及啟用論據的視圖會把等級強制設為 0。
- `ArgumentForm` 對一般論點使用 0–3 的選項驗證；`create_topic()`、`activate_topic()` 則直接把 POST 的等級轉為整數，沒有用同一表單驗證。等級是作者輸入，法院頁也稱「被告自稱」；沒有外部檢核。
- 前端將 Level 1 卡片預設折疊、Level 3 加強高亮；證據等級不加入熱度、共識票數、AI 相似度或陪審票權。
- `analyze_content()` 的 prompt 要求 reason 不超過 20 字、tags 為 1–5 個；程式只在缺少 `tags` key 時補空陣列，未驗證 tags 數量／型別、reason 長度或模型是否遵循 JSON 語義。Prompt 要求不等於伺服器端硬限制。

## 6. 其他直接影響業務規則的管理命令及資料流程

來源：`topics/management/commands/` 與倉庫根目錄 `insert_logic_demo.py`。

- `seed_data` 先刪除所有 username 以 `test_user_` 開頭的使用者，再造 20 位測試帳號；信譽隨機 20–95、AP 隨機 5–20；建立演示論據、隨機投票與一個被人工設為 `FROZEN` 的案件。這是非生產用種子資料，不是一般線上規則。
- `insert_logic_demo.py` 建立手工 ArticleAnalysis/DAG 與關聯資料，可直接寫入狀態、`downvotes`、Topic、節點和信譽等值；示範資料不等同於 AI 真正推理，也會影響使用該資料庫時的狀態展示。
- `export_audit` 和 Django admin 可匯出 CaseAuditLog payload；目前沒有完整重播抽選所需的原亂數種子或鏈式 hash 校驗。

## 7. 與 v1.1 白皮書及現有文件的偏差

以下按白皮書章節概念對照；白皮書多為設計原則，並未指定本文列出的數值門檻。現有 `README.md`、`IMPLEMENTATION_STATUS.md` 已將不少功能標為 prototype／roadmap，本文補上目前程式的具體數值與可驗證缺口。

| 白皮書概念 | 目前程式的實際情況／差異 |
|---|---|
| AP 讓重用既有論證遠低於重複建立新論證的成本 | 普通回覆會新建 `Topic`，一般 2 AP、延伸 5 AP；升級 3 AP；新議題 5 AP。沒有明確零成本重用既有節點的提交路徑。 |
| 信譽由他人認可緩慢累積，影響行動力上限 | 一次他人 upvote +0.1；司法裁決一次性增減可達 10 或每筆動議 +/-1、-5；已認證帳號重送 Demo 認證現在不會抬高低信譽或 AP。每日 AP 公式受信譽影響，餘額並無上限。 |
| 雙軌實人／唯一性驗證，未驗證者有明確低信任權限 | 當前只有自行勾選聲明的 `DEMO_VERIFIED`；沒有 World ID、KYC、Token 或反重複身份資料。未認證仍可發文、投票；未形成女巫防護。 |
| 認證層級控制高成本 AI 配額 | 所有人名義上皆 10 次；計數會在跨日 AP 刷新時歸零，但 force-submit 可跳過，啟用論據的 AI 不計入配額。 |
| 用論證拓撲代替流量熱度 | 首頁仍以支持／反對論據票數總和排序，且沒有時間衰減；這與白皮書批判流量排序的理念存在取捨差異。 |
| 平台不替人裁決真相 | 邏輯室把「支持票多於反對票」顯示為 `TRUE`，反之 `FALSE`；沒有最小樣本或信心規則，且這些票數來源與議題進度條不是同一套。 |
| 陪審匿名抽選、利益回避及依公眾質疑倍數升級復審 | 角色回避在覆核後端有明確防護；修復後頁面與抽選使用相同動態門檻，投票端重查案件狀態和每日 3 票上限。候選不足時案件仍無法進展；公眾覆核只計數／排序，沒有白皮書描述的倍數門檻或復審。 |
| 跨語言高熱議題語義連接 | 有固定 `heat>=50`、cosine `>=0.85` 的實驗命令及雙語過濾；匹配品質與語義門檻未驗證，且註解所稱 heat=0 與實際值不同。 |
| 高低證據分級及來源評估 | UI 以作者填寫的 0–3 級別標示，Level 1 預設折疊、Level 3 高亮；沒有獨立核實來源，等級不參與熱度、共識或裁決權重。 |
| 長文前提一旦證偽，依賴結論向上熔斷 | 前端實作的是只傳播 FALSE 的可視化規則，不完整傳播 TRUE/UNKNOWN；後端已修復兄弟群 gate 聚合、葉節點狀態覆寫、環路及孤兒 parent 問題。 |
| 去中心化司法、貢獻者治理與程序獨立 | 現有是集中式 Django/資料庫/admin 流程；抽選記錄不足以重演，`CaseReviewTrigger`、`CaseChallenge` 等尚未接入裁決流程。README 已把完整去中心化與治理列為未完成設計。 |

白皮書參照：Project-Veritas-Design `README.md` 第 2–10 節（扁平議題網絡、AP/信譽、實人認證、圖譜、蟲洞、AI 配額、司法／複核、證據分級及長文邏輯解剖）；倉庫現有 `README.md` 的機制表及 `IMPLEMENTATION_STATUS.md` 的 prototype／roadmap 說明。

## 8. Z3 驗證結果與可重現方式

在目前 `.venv` 中安裝 `z3-solver`，沒有改動 `requirements.txt`。執行：

```powershell
.\.venv\Scripts\python.exe scripts\verify_logic_z3.py
```

### 8.1 求解器結果摘要

| 檢查項 | 結果 | 解讀 |
|---|---|---|
| 後端 AND 全 9 組、OR 全 9 組二元輸入 | 全為 `UNSAT`（不存在真值反例） | `_propagate_node_status()` 對局部兩輸入真值表符合 Kleene 強三值邏輯。 |
| 前端父節點的完整三值傳播 | `SAT` 反例：AND(TRUE, TRUE)、OR(TRUE, UNKNOWN) 等 | 前端只把繼承失敗設為 FALSE，不會將成立狀態向父節點更新成 TRUE。 |
| 修復後 normalizer 的 AND 父節點 | `UNSAT`：FALSE、TRUE 子節點導致父節點結果不符合 Kleene AND 的反例不可成立 | 節點狀態按葉至根的拓撲順序更新；葉節點狀態保留。 |
| 環路／無效 parent | `UNSAT`：正規化輸出仍含 A↔B 或 missing parent 的反例不可成立 | 環路邊會被斷開；缺失父節點會被設為 `None`。 |
| 發文／投票/撤票／舉報的 AP 淨增 | `UNSAT`：只考慮發文／投票成本、無外部認可、無退款，AP 增量不能大於 0 | 動議路由已接通並加入類型及作者校驗；此子流程結論不包括陪審獎勵。 |
| 每日 AI 配額恢復 | `UNSAT`：已跨日歸零的計數仍保持 `>=10` 的反例不可成立 | `refresh_ap_if_needed()` 跨日同步清零 AI 計數。 |
| 陪審 AP 增長／每日上限 | `UNSAT`：四張成功投票在每日 `<3` 限制下不可同時被接受 | 投票流程在 atomic transaction 內鎖定 Profile 與 Trial；最多接受 3 張票、最多 +6 AP。生產資料庫鎖語義尚未做負載測試。 |
| 已認證低信譽帳號重複認證 | `UNSAT`：已認證、無外部認可而重送認證後信譽或 AP 增加的反例不可成立 | 重複 Demo 認證會提前返回，不再重設信譽或 AP。 |
| 已認證 AP 重置低於 3 | 高／低信譽兩支均 `UNSAT` | 每次跨日恢復至少 3 AP；未認證固定 5。故單靠每日 AP 公式不會永遠維持零 AP。 |
| `reputation > 50` 分支是否必要 | `UNSAT`：門檻 `>=50.1` 且 `reputation >= threshold` 時不可能 `<=50` | 此條件冗餘。 |
| 動態門檻與抽選池 | `UNSAT`：符合頁面門檻但未符合候選池相同門檻的狀態不可成立 | UI 與抽選共用動態門檻並要求 Demo 認證。 |
| 候選池小於預設 quorum | `SAT`：0 人候選、需要 7 人、指派 0 人 | 案件無人能投票，持續 `RECRUITING`。 |
| 平票 | `SAT`：4:4 滿足 `guilty <= innocent` | `settle_trial()` 將平票判為 `INNOCENT`。 |
| 公眾覆核角色回避 | `UNSAT`：成功覆核條件同時為作者／動議者／陪審員 | 後端角色排除條件完備；未評估並發資料修改。 |

`UNSAT` 僅代表本腳本建立的公式下不存在該反例；不代表整個系統已證明安全。`SAT` 的 Z3 model 是輸入邊界，不一定代表真實資料庫中已存在該帳號／案件。

### 8.2 專案驗證命令

初始審計執行結果：

- `.venv\Scripts\python.exe scripts\verify_logic_z3.py`：完成，含上述 SAT/UNSAT 結果。
- `.venv\Scripts\python.exe manage.py check`：通過，無 system check issue。
- `.venv\Scripts\python.exe manage.py test topics.tests_jury`：1 個測試通過。
- `.venv\Scripts\python.exe manage.py test topics`：初始審計時 22 個測試通過。
- Django Template Engine 實際渲染 `{{ 3|add:"-today_votes" }} / 3` 為 `' / 3'`，並渲染 `{{ 10|add:"-profile.daily_ai_count" }} / 10` 為 `' / 10'`。

### 8.3 後續修復狀態與複驗

依本次修復要求，已完成以下範圍；沒有實作 World ID、去中心化或公眾複審升級等 Roadmap 功能：

1. 註冊與模板一致的程序性動議路由；拒絕非法 `motion_type` 及作者自我舉報，拒絕時不扣 AP、不建 `MotionRecord`。
2. 已為 `DEMO_VERIFIED` 的帳號重複提交認證時提前返回，不重設 reputation 或 AP。
3. 跨日刷新 AP 時將 `daily_ai_count` 重設為 0。
4. 法院頁與陪審抽選池使用同一動態信譽門檻；頁面准入也要求 Demo 認證。投票端在 atomic transaction 中鎖定 Trial 與 Profile，拒絕非 `RECRUITING` 案件及當日已有 3 票的使用者。
5. 後端視圖計算並傳入 `remaining_hearings`、`remaining_ai_quota`，模板直接輸出計算值。
6. DAG 正規化器保留葉節點狀態，以子節點兄弟群按拓撲順序聚合至父節點；缺失 parent 會被清空，環路會被斷開。

本次複驗結果：

- `.venv\Scripts\python.exe manage.py test topics`：35 個測試通過（包含新增的 13 個業務修復回歸測試）。
- `.venv\Scripts\python.exe manage.py check` 與本次修改 Python 檔案的 `py_compile`：通過。
- `.venv\Scripts\python.exe scripts\verify_logic_z3.py`：已修復的動議路由／輸入校驗、重複 Demo 認證、每日 AI 配額、陪審門檻／每日票數／Trial 狀態及 DAG 規則反例均為 `UNSAT`；未修復的前端 TRUE 傳播、quorum 不足及平票仍有 `SAT` 反例。

仍保留的發現包括前端不傳播 TRUE 的三值狀態、候選池不足時案件無法進展及平票走無罪分支。每日票數檢查已有交易與列鎖保護，但生產資料庫鎖行為尚未經併發測試。更早章節的其他 `SAT`／`UNSAT` 結果是初始審計快照，不能當成修復後的現況。

## 8.4 後續階段功能擴展說明

本節記錄後續階段的實作狀態；它不改寫第 1–8.3 節的歷史審計結果。

- **投票唯一性：** `VoteRecord(user, topic)` 有資料庫唯一約束，投票視圖另在交易中檢查重複票、AP 與自投；確認彈窗說明 1 AP 成本及議題遭裁定違規時可能承擔的信譽處罰，已投票控制項會灰顯。資料庫約束是最後一道重複記錄防線。
- **拓荒者階段：** `SitePhaseConfig` 儲存階段及話題／用戶里程碑目標。拓荒者新帳號及每日 AP 恢復為常規基數的三倍；階段生效期間法院與程序性動議被攔截，頁面顯示目前進度。目標達成不會自動切換階段，仍由管理員手動切換；拓荒者徽章為永久榮譽，不給予額外投票權或司法權。
- **Relation 層級斷鏈：** 五筆有效的離題動議會凍結特定 `Relation`，並預扣建立者 3 信譽；陪審有罪只將該關聯設為 `SEVERED`，不改動來源或目標 Topic 狀態。無罪則恢復關聯、返還建立者 3 信譽與 5 AP，並扣減動議者信譽。這些是現行應用規則，不代表經驗證的公平性。
- **OpenRouter 無狀態透傳邊界：** OAuth 採瀏覽器端 PKCE；使用者 Key 存於當前分頁的 `sessionStorage`，伺服器不持久化該 Key，但分析請求會短暫將 Key 傳到伺服器，再透傳至 OpenRouter。Embedding 仍使用站點設定的服務。可用模型清單由前端動態載入；成功分析記錄 `model_used`，`claims`/`inferences` 正向因果結構會編譯成圖譜節點。報告預設私有；失敗分析只供擁有者查看，不能公開或出現在公開列表中。
- **驗證快照：** 本次 `manage.py check` 通過；`manage.py test topics` 共 59 個測試通過；`scripts/verify_logic_z3.py` 完成。前端未傳遞 TRUE、陪審候選不足及平票分支仍有 `SAT` 邊界案例，Z3 結果不等於生產併發或端到端安全證明。
