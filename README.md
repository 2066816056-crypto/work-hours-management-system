# 工时项目日报系统

这是一个基于 Python 标准库 HTTP 服务和 SQLite 的工时/日报系统。

## 客户隔离方式

当前版本采用“同一台服务器、每个客户独立实例和独立 SQLite 数据库”的低风险方案。每个实例必须设置不同的：

- `DATA_DIR`：数据库、上传文件、导出文件和本地备份目录；
- `PORT`：实例监听端口；
- `AUTH_USERNAME` / `AUTH_PASSWORD`：管理员账号；
- `AUTH_VIEWER_USERNAME` / `AUTH_VIEWER_PASSWORD`：可选的只读账号。
- `AUTH_FORCE_PASSWORD_CHANGE=1`：新客户实例首次登录后必须修改临时密码；修改后的密码保存在该实例自己的 SQLite 数据库中。

不要让两个客户实例共用同一个 `DATA_DIR`，也不要把 `data/`、`.env`、数据库备份或真实密码提交到 GitHub。

## 启动示例

在 Linux 服务器上，可按如下方式启动一个客户实例：

```bash
export DATA_DIR=/srv/daily-report/customer-a-data
export HOST=127.0.0.1
export PORT=8767
export AUTH_USERNAME=customer_a_admin
export AUTH_PASSWORD='replace-with-a-long-random-password'
export AUTH_VIEWER_USERNAME=customer_a_viewer
export AUTH_VIEWER_PASSWORD='replace-with-a-different-long-random-password'
export AUTH_FORCE_PASSWORD_CHANGE=1
export AUTH_SECURE_COOKIE=1
python app.py
```

正式公开访问时，应由 Nginx 或 Caddy 提供 HTTPS，并把不同客户映射到不同端口或子域名。不要直接使用明文 HTTP 传递账号密码。

## 更新和备份原则

1. 先停止或隔离测试实例，备份对应客户的 `DATA_DIR`。
2. 在测试实例上验证登录、项目、工时、报表和导出。
3. 通过 Git 提交一个有意义的版本，再更新正式实例。
4. 更新失败时恢复代码版本和对应的数据备份。

当前程序的数据库迁移会在变更前创建本地 SQLite 备份；正式环境仍应配置独立的定期异地备份。
