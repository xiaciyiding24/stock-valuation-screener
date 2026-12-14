# 定时任务配置

## A 股收盘时间

- **早盘**：09:30 - 11:30
- **午盘**：13:00 - 15:00
- **收盘**：15:00
- **推荐扫描时间**：15:30 - 16:00（数据稳定后）

## Windows 任务计划程序

> **v1.4 变更**：原 `run_daily.bat` 已删除（被部分上传系统拒绝 `.bat` 文件），改用 `cmd /c` 内联命令。

### 方法 1：图形界面

1. 打开「任务计划程序」(`taskschd.msc`)
2. 点击「创建任务」
3. **常规**选项卡：
   - 名称：`StockScreenerDaily`
   - 描述：每日 A 股估值扫描
4. **触发器**选项卡：
   - 新建 → 选择「每天」
   - 起始时间：`15:30:00`
   - 勾选"仅在工作日运行"（周一至周五）
5. **操作**选项卡：
   - 新建 → 选择「启动程序」
   - 程序：`cmd`
   - 参数：`/c cd /d "D:\claude 开发\skill of me\stock-valuation-screener" && python scripts\daily_scan.py`
   - 起始于：`D:\claude 开发\skill of me\stock-valuation-screener`
6. **设置**选项卡：
   - 勾选"如果任务失败，按以下频率重新启动"
   - 重新启动间隔：5 分钟

### 方法 2：命令行（推荐，幂等）

```cmd
schtasks /create /tn "StockScreenerDaily" ^
  /tr "cmd /c cd /d \"D:\claude 开发\skill of me\stock-valuation-screener\" && python scripts\daily_scan.py" ^
  /sc weekly /d MON,TUE,WED,THU,FRI ^
  /st 15:30:00
```

### 验证任务已创建

```cmd
schtasks /query /tn "StockScreenerDaily"
```

### 手动运行测试

```cmd
schtasks /run /tn "StockScreenerDaily"
```

### 删除任务

```cmd
schtasks /delete /tn "StockScreenerDaily" /f
```

## Linux cron

```cron
# 编辑 crontab
crontab -e

# 添加（每个工作日 15:30 执行）
30 15 * * 1-5 cd /opt/stock-valuation-screener && python scripts/daily_scan.py >> logs/daily.log 2>&1
```

## 等价命令（替代原 .bat）

```cmd
cd /d "D:\claude 开发\skill of me\stock-valuation-screener"
python scripts\daily_scan.py --output outputs\valuation_screen_%DATE%.xlsx
```

> 注：用 `%DATE%` 切片在中文 Windows 区域下可能产生 `2026/08/09 周六` 等错误格式。
> 推荐改用 PowerShell 取日期：
> ```cmd
> for /f "delims=" %i in ('powershell -NoProfile -Command "Get-Date -Format 'yyyy-MM-dd'"') do set DATE=%i
> ```

## 邮件通知（可选）

如需扫描完成后邮件通知，使用 PowerShell：

```cmd
cd /d "D:\claude 开发\skill of me\stock-valuation-screener"
python scripts\daily_scan.py --output outputs\valuation_screen_%DATE%.xlsx
if %errorlevel% equ 0 (
    powershell -Command "Send-MailMessage -From 'screener@example.com' -To 'me@example.com' -Subject '估值扫描完成' -Body '见 outputs 目录' -SmtpServer 'smtp.example.com'"
)
```

## 日志管理

- 日志目录：`logs/`
- 每日一个日志文件：`logs/daily_2026-08-09.log`
- 保留策略：建议保留最近 30 天，更早的自动删除

## 首次部署检查清单

- [ ] Python 3.8+ 已安装
- [ ] `pip install -r requirements.txt` 已运行
- [ ] `python scripts/daily_scan.py --demo` 成功（验证基础流程）
- [ ] `python scripts/daily_scan.py` 成功（验证 akshare 连通性）
- [ ] Windows 任务计划程序已配置并测试
- [ ] 输出目录 `outputs/` 已确认
- [ ] 日志目录 `logs/` 已确认

## 故障排查

| 症状 | 原因 | 解决 |
|---|---|---|
| 任务未触发 | Windows 时间不准 | 用网络时间同步 |
| akshare 超时 | 网络问题 | 增加 `retry` 和 `timeout` |
| 输出文件为空 | 数据获取失败 | 检查 `logs/daily.log` |
| Excel 打开报错 | openpyxl 版本问题 | `pip install -U openpyxl` |
| 上传系统拒绝 .bat | 安全策略 | v1.4 起改用 cmd /c 内联命令 |