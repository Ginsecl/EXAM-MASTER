# EXAM-MASTER 服务器部署手册

面向：把本机 `E:\CodeProject\EXAM-MASTER` 部署到一台 Ubuntu 云服务器（腾讯云/阿里云等），通过公网域名或 IP 访问，供少量人（自己/同学）刷题。

技术栈：Flask + SQLite + 服务端渲染模板，纯 Python，无前端构建步骤。

---

## 0. 部署前须知

| 项目 | 说明 |
|---|---|
| 运行方式 | 用 **gunicorn** 跑 `app:app`，**不要**用 `python app.py`（那是开发服务器，单线程、不安全） |
| 数据文件 | `database.db`（SQLite，被 .gitignore 忽略，不在 git 里） |
| 题库来源 | 首次启动时若库里没有题目，会自动从 `questions.csv` 导入 |
| 注册开关 | 默认 **关闭注册**，账号用 `manage.py` 手动创建 |
| SECRET_KEY | **必须**在服务器设置，否则登录会话可被伪造 |

> 建议：`database.db` **不要**打包上传，让服务器首次启动时从 `questions.csv` 重新生成（题库一致、账号为空、更干净）。

---

## 1. 本地打包

在 Windows 的 git-bash 里，进入项目目录：

```bash
cd /e/CodeProject/EXAM-MASTER
zip -r exam.zip . \
  -x "database.db" \
  -x "__pycache__/*" \
  -x ".git/*" \
  -x ".idea/*" \
  -x "*.bak" \
  -x "tools/*" \
  -x "docs/*" \
  -x "tests/*" \
  -x "ExamMasterAndroid/*"
```

包内的关键文件（部署只需要这些）：

```
app.py
db.py
manage.py
questions.csv
requirements.txt
static/           # css/js
templates/        # 页面模板
```

---

## 2. 上传到服务器

```bash
# 方式一：scp
scp exam.zip 用户@服务器IP:~/

# 方式二：如果服务器已配好 SSH 免密，rsync 更快，可重复同步
rsync -avz --exclude database.db ./ 用户@服务器IP:~/exam/
```

---

## 3. 服务器准备（Ubuntu）

SSH 登录服务器后：

```bash
# 系统依赖
sudo apt update
sudo apt install -y python3 python3-pip python3-venv unzip nginx

# 解压
mkdir -p ~/exam && cd ~/exam
unzip -o ~/exam.zip

# 建虚拟环境并装依赖
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install gunicorn
```

`requirements.txt` 内容（Flask 2.3.3 / Werkzeug 2.3.7），装完可用下面命令确认：

```bash
python -c "import flask; print(flask.__version__)"   # 应输出 2.3.3
```

---

## 4. 创建账号

注册默认关闭，用 `manage.py` 建号（**在虚拟环境激活状态下**）：

```bash
cd ~/exam
source .venv/bin/activate

python manage.py add 张三 密码123456    # 新建账号
python manage.py list                   # 查看所有账号
python manage.py passwd 张三 新密码      # 重置密码
python manage.py del 张三               # 删除账号
```

> 注意：`manage.py` 依赖 `database.db`。首次运行任意命令会自动创建库并导入 `questions.csv` 的题目。

---

## 5. 用 gunicorn 启动（手动验证）

```bash
cd ~/exam
source .venv/bin/activate
export SECRET_KEY="请换成一段足够长的随机字符串"

gunicorn -w 2 -b 127.0.0.1:8000 app:app
```

看到 `Listening at: http://127.0.0.1:8000` 即成功。此时服务器本机可访问，但公网还进不来（需要 nginx + 安全组）。

> 生成随机 SECRET_KEY：
> ```bash
> python -c "import secrets; print(secrets.token_hex(32))"
> ```

---

## 6. 配置 systemd 托管（开机自启、后台常驻）

先停掉手动跑的那个（Ctrl+C），然后：

```bash
sudo tee /etc/systemd/system/exam.service > /dev/null <<'EOF'
[Unit]
Description=EXAM-MASTER Flask app
After=network.target

[Service]
User=你的用户名
WorkingDirectory=/home/你的用户名/exam
Environment="SECRET_KEY=请换成随机字符串"
# 默认关闭注册；要临时开放改成 "ALLOW_REGISTRATION=1"
Environment="ALLOW_REGISTRATION=0"
ExecStart=/home/你的用户名/exam/.venv/bin/gunicorn -w 2 -b 127.0.0.1:8000 app:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

# 重载并启动
sudo systemctl daemon-reload
sudo systemctl enable --now exam

# 查看状态 / 日志
sudo systemctl status exam
sudo journalctl -u exam -f
```

> 把上面所有 `你的用户名` 换成实际的服务器用户名（`whoami` 可查），路径要与实际解压位置一致。

---

## 7. 配置 nginx 反向代理

```bash
sudo tee /etc/nginx/sites-available/exam > /dev/null <<'EOF'
server {
    listen 80;
    server_name 你的域名或服务器公网IP;

    client_max_body_size 20m;   # 允许上传较大的题库 CSV

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
EOF

sudo ln -sf /etc/nginx/sites-available/exam /etc/nginx/sites-enabled/exam
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t          # 语法检查
sudo systemctl reload nginx
```

---

## 8. 放行安全组 / 防火墙

- **云控制台**：腾讯云/阿里云 → 安全组 → 放行 **80**（HTTP）和 **443**（HTTPS，如配了证书）入站。
- **服务器本机防火墙**（若开了 ufw）：
  ```bash
  sudo ufw allow 'Nginx Full'
  sudo ufw allow OpenSSH
  ```

> 8000 端口**不需要**对外开放，它只被 nginx 从本机访问。

此时访问 `http://你的IP` 应能看到登录页。

---

## 9. 配置 HTTPS（强烈建议，公网必做）

用 Let's Encrypt 免费证书（需要一个已解析到服务器的域名）：

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d 你的域名
```

按提示走完，certbot 会自动改 nginx 配置并开启 443。它还会装定时任务自动续期。

> 没有域名、只用 IP 的话可以跳过这步，但登录密码会以明文在公网传输，风险自负。

---

## 10. 日常运维

```bash
# 重启应用（改代码后）
sudo systemctl restart exam

# 更新题库：本机改好 questions.csv 后上传覆盖，然后
cd ~/exam
source .venv/bin/activate
python -c "import app as A; from db import import_csv; \
  A.app.app_context().push(); \
  print(import_csv(open('questions.csv',encoding='utf-8-sig').read()))"
sudo systemctl restart exam

# 备份数据库（含所有账号与答题记录）
cp ~/exam/database.db ~/exam/database.db.bak.$(date +%Y%m%d)

# 升级依赖（一般不需要）
source .venv/bin/activate && pip install -U -r requirements.txt
```

---

## 11. 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 浏览器打不开 | 安全组没放行 80；或 nginx 没起：`sudo systemctl status nginx` |
| 502 Bad Gateway | gunicorn 没跑起来，看 `sudo journalctl -u exam -n 50` |
| 登录后立刻掉线 / 需重新登录 | `SECRET_KEY` 没设或每次重启都变，务必在 systemd 里固定 |
| 页面样式丢失 | `static/` 目录没上传成功 |
| 题库是空的 | `questions.csv` 没上传，或库已存在但题目被清过；确认文件在项目根目录 |
| 想开放注册 | systemd 里 `Environment="ALLOW_REGISTRATION=1"` 后 `sudo systemctl restart exam` |
| 上传大 CSV 报 413 | nginx 的 `client_max_body_size` 调大 |

---

## 12. 安全提醒

这个项目是**个人复习工具**级别，公开到公网要注意：

- 必须设置 `SECRET_KEY`，必须走 HTTPS。
- 注册默认已关闭，账号只由你通过 `manage.py` 发放。
- 项目没有 CSRF 防护、登录无失败次数限制。若担心被扫，可在 nginx 加一层 Basic 认证：
  ```bash
  sudo apt install -y apache2-utils
  sudo htpasswd -c /etc/nginx/.htpasswd 你的名字
  # 在 nginx 的 location / 里加：
  #   auth_basic "Restricted";
  #   auth_basic_user_file /etc/nginx/.htpasswd;
  sudo systemctl reload nginx
  ```
- 不要把这个地址公开发到群/论坛。

---

## 附：一页速查

```bash
# 服务器上最常用的 5 条
sudo systemctl restart exam          # 重启应用
sudo systemctl status exam           # 看状态
sudo journalctl -u exam -f           # 看实时日志
cd ~/exam && source .venv/bin/activate && python manage.py add 用户 密码   # 开号
sudo nginx -t && sudo systemctl reload nginx   # 改完 nginx 后重载
```
