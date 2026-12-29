# Notify-Ip-Change

监控服务器的公网 IP，IP 变动时自动调用通知接口。

适用场景：服务器有公网 IP，但每隔几天会变，需要在变化后通知别的系统更新地址。

## 工作原理

1. 每 10 秒向查 IP 的网站询问一次本机的公网 IP，每轮轮流问其中 2 个。
2. **2 个网站给出同一个 IP** 才认为结果可信；某个网站失败会自动换下一个。
3. 这个 IP 和上次记录的不一样，就执行 `notify.sh <新IP>`，脚本里用 curl 调用你的通知接口。
4. 脚本执行成功后记录新 IP；失败则 10 秒后重试。

说明：

- **只在 IP 变动时通知**。第一次启动只记录当前 IP，不通知。
- 只接受合法的公网 IPv4，不会推送空 IP 或内网 IP。
- 上次记录的 IP 保存在 `data/last_ip.txt`，重启容器不会重复通知。

## 部署

需要 Docker 和 Docker Compose。

```bash
git clone <仓库地址>
cd Notify-Ip-Change

# 1. 准备通知脚本，把里面的地址换成你自己的接口
cp notify.sh.example notify.sh
vi notify.sh

# 2. 手动测试一下脚本（会真的调用接口，请填当前真实 IP）
sh notify.sh $(curl -4 -s ip.3322.net)

# 3. 启动
docker compose up -d --build
```

> 必须先创建 `notify.sh` 再启动，否则 Docker 会把它当成目录创建出来。

## 配置通知接口：notify.sh

IP 变动时程序执行 `sh notify.sh <新IP>`。一行一个接口，IP 的位置写成 `${IP}`：

```sh
set -e
IP=$1
C="curl -sS -m 10 --fail-with-body -w \n"

# GET
$C "https://example.com/api/update_ip?ip=${IP}&key=YOUR_KEY"

# POST
$C -X POST "https://example.com/api/update_ip" -H "Content-Type: application/json" -d "{\"ip\":\"${IP}\"}"
```

- 任何一条 curl 连不上或返回 4xx/5xx，脚本即失败，10 秒后整个脚本重新执行。
- 修改 `notify.sh` 后不需要重建镜像，也不需要重启，下次 IP 变动时生效。
- `notify.sh` 里有接口的 key，已在 `.gitignore` 中排除，不会上传。

## 其他配置：.env

| 变量 | 默认值 | 说明 |
|---|---|---|
| `CHECK_INTERVAL` | 10 | 轮询间隔（秒） |
| `CONFIRM_COUNT` | 2 | 几个网站给出同一个 IP 才算数 |
| `LOG_KEEP_DAYS` | 60 | 日志保留天数 |

修改后执行 `docker compose up -d` 生效。

查 IP 的网站列表在 `app/main.py` 的 `SOURCES` 里，修改后需要 `docker compose up -d --build`。

## 日志

日志在 `logs/app.log`，每天切分一个文件（如 `app.log.2026-12-28`），保留 60 天。每次查询、IP 变动、通知接口的返回都会记录。

```bash
tail -f logs/app.log               # 实时查看
grep 查询 logs/app.log             # 轮询记录
grep "IP 变动" logs/app.log*       # 历史上所有的 IP 变动
grep 通知 logs/app.log*            # 通知记录和接口返回
```

日志示例：

```
2026-12-29 09:08:00,102 INFO 查询 http://ip.3322.net -> 171.217.126.206
2026-12-29 09:08:00,276 INFO 查询 https://myip.ipip.net -> 171.217.126.206
2026-12-29 09:08:10,431 INFO IP 变动: 171.217.126.206 -> 171.217.130.15
2026-12-29 09:08:10,936 INFO 通知脚本 推送IP=171.217.130.15 退出码=0 输出:
{"msg":"成功","code":0}
```

## 查看状态

```bash
curl 127.0.0.1:8900/status
```

返回上次记录的 IP、当前 IP、最近一次检查和通知的时间。端口只在服务器本机开放。

## 常用操作

```bash
docker compose ps                  # 是否在运行
docker compose restart             # 重启
docker compose down                # 停止
sh notify.sh <IP>                  # 手动推送一次
rm data/last_ip.txt                # 清除记录（重启后会重新记录当前 IP，不通知）
```

## 目录结构

```
app/main.py           程序本体
notify.sh.example     通知脚本模板
notify.sh             你自己的通知脚本（不上传）
.env                  配置
docker-compose.yml
Dockerfile
logs/                 日志（自动生成）
data/                 上次记录的 IP（自动生成）
```
