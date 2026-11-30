---
name: kimi-musume-pet
description: 安装、修复或调整 Kimi 娘桌面宠物；提供静态待机、Work 任务提示音、额度变化气泡、拖动和边缘吸附。用户提到 Kimi 娘桌宠、安装桌宠、额度提醒或任务完成声音时使用。
---

# Kimi 娘桌宠

## 包内资源与边界

技能加载结果中的 `dir` 指向本技能目录，插件根目录是其上两级。所有资源均随插件携带：

- `assets/pets/kimi-musume-pet-static/`：静态版，只含 `pet.json` 和 `spritesheet.png`。
- `assets/index.html`：静态版定制页面。
- `assets/quota_sync.py`：Windows 额度同步代码。
- `assets/automation.template.json`：不含个人 ID、历史记录或凭据的任务模板。

不要把 `.env`、账号令牌、历史额度快照或本机绝对路径打入桌宠包。不要修改 Kimi 客户端程序文件。此插件仅支持 Windows 版 Kimi Work；macOS 的令牌存储不同，不要直接运行 Windows 额度脚本。

## 安装静态桌宠

用户要求安装桌宠时：

1. 将插件内 `assets/pets/kimi-musume-pet-static/` 复制到当前工作区的 `pets/` 下；`Widget.installPet` 的 `packagePath` 使用当前工作区相对路径。
2. 调用 `Widget.installPet` 安装 `kimi-musume-pet-static`。重复安装同一 id 会复用 Widget，但只更新 `pet.json` 和图像，不会覆盖定制页面。
3. 用 `Widget.read` 取得 Widget 的 `workspaceRoot`，把 `assets/index.html` 复制为其 `workspace/index.html`。
4. 执行 `Widget.validate`。引导用户在“设置 → 桌宠配置／桌面宠物”中启用“Kimi 娘（静态待机）”。

静态版平时只有角色本体，没有气泡；待机只显示睁眼第一帧。工作、等待、拖动、提示音和气泡均保留。

## 安装额度同步

先检查现有任务，避免重复创建。已有同名且配置兼容的“Kimi 娘额度同步”任务时，复用并修复绑定；不要覆盖用户其他任务。

需要新建时，以 `assets/automation.template.json` 为 `AutomationCreate` 的合同：

1. 创建手动触发、Python `code` 执行、`artifact` 结果的任务；创建后保持停用，除非用户明确说“启用”或“安装并启用”。
2. 将 `assets/quota_sync.py` 复制到创建结果返回的 `codeEntry` 路径。
3. 为静态版创建 `automation_widget` Binding，使 `main` 数据投递到对应 Widget。
4. 执行 `Widget.validate` 和 `Binding.validate`。
5. 启用前必须调用 `AutomationControl.getQuota`，检查 `widget` 类别；只有用户明确要求启用时才执行 `enable`，并重新读取任务确认状态。
6. 可执行一次查询建立基准并验证投递。第一次只建立基准，不显示历史消耗；后续变化由相邻成功采样计算。查询不调用模型或付费插件。

这是 Pet 专用 Widget，不创建 Canvas，也不要求选择看板。客户端原生“设置 → 桌宠配置”不支持插件自定义开关；停用额度任务请在任务卡片或任务中心操作，不要声称设置页新增了开关。

## 数据安全约定

- 额度脚本只读取当前 Windows 用户的 Kimi 桌面端登录存储；加密存储通过系统 DPAPI 解密。不得输出、保存到分享包或投递访问令牌、刷新令牌。
- 只有访问令牌临近过期时才刷新；回写采用原子替换，并避免覆盖已经变化的刷新令牌。不得生成 `.kwbak` 或其他凭据备份。
- 网络请求只允许 `https://www.kimi.com/` 下的固定额度与刷新接口，禁止跟随重定向。不要增加第三方统计、遥测或下载地址。
- 本地基准文件只保存 `usedRatioPct` 和 `boosterLeftYuan`；artifact 只包含模板 schema 中的六个字段。
- 页面动态文本使用 `textContent`；静态 SVG 才可使用 `innerHTML`。宿主 `message` 事件必须校验 `event.source === parent`。
- 登录链接只允许 `https://www.kimi.com/`，使用 `target="_blank"` 和 `rel="noopener noreferrer"`。

## 提醒行为

- 监听 `window.DaimonWidget.conversations.status` 中 **Work 任务**从运行变为完成或失败，以及需要手动确认权限的状态；播放对应提示音。
- 非额度任务完成或失败后触发一次查询。查询中不重复触发；紧邻完成多个任务时，在当前查询后补查一次。
- “Kimi 娘额度同步”自身不得播放失败音、再次触发查询或形成循环。
- 查询结果显示当前订阅已用比例、加油包余额及本次变化。订阅差值为“本次已用比例 − 上次已用比例”；加油包正差值表示消耗，负差值表示增加。
- 额度卡片和失败卡片停留 30 秒，可点击“×”关闭。失败时提示可能是登录失效或接口异常，并提供“打开 Kimi 网页登录”链接；不自动重试。
- `conversations.status` 是 Work 会话投影，不能据此承诺 kimi.com Chat 页面任务完成提醒。
- 接口属于 Kimi 内部接口，未来可能调整；未登录、网络失败或字段缺失时不得编造数值。

## 维护

修改图像后重新 `installPet`；修改页面后同步到静态版 Widget 并验证。修改额度代码后运行安全测试和一次真实查询，确认任务成功及 Binding 投递成功。不得仅凭创建成功宣称自动提醒可用。
