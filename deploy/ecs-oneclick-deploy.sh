#!/usr/bin/env bash
# 智学工坊 AI-Lab · 华为云 ECS 一键部署脚本（公开演示版）
# 支持系统：Ubuntu 22.04 / 24.04、Debian 12、Huawei Cloud EulerOS / CentOS / AlmaLinux
# 使用方式（在华为云 ECS 上以 root 运行）：
#   sudo bash deploy/ecs-oneclick-deploy.sh

set -euo pipefail

APP_USER="ai-lab"
APP_DIR="/opt/ai-lab"
DATA_DIR="/var/lib/ai-lab"
LOG_DIR="/var/log/ai-lab"
ETC_DIR="/etc/ai-lab"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ "${EUID}" -ne 0 ]]; then
  echo "请使用 root 或 sudo 运行此脚本：sudo bash $0" >&2
  exit 1
fi

echo "[1/6] 安装 Python 3 与 Nginx 依赖..."
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y python3 nginx curl rsync
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y python3 nginx curl rsync
elif command -v yum >/dev/null 2>&1; then
  yum install -y python3 nginx curl rsync
else
  echo "未识别的包管理器，请手动安装 python3、nginx、curl、rsync 后重试。" >&2
  exit 1
fi

echo "[2/6] 创建隔离运行用户与目录..."
if ! id -u "${APP_USER}" >/dev/null 2>&1; then
  useradd --system --no-create-home --shell /usr/sbin/nologin "${APP_USER}" || \
    useradd --system --no-create-home --shell /sbin/nologin "${APP_USER}"
fi
mkdir -p "${APP_DIR}" "${DATA_DIR}" "${LOG_DIR}" "${ETC_DIR}"
chown -R "${APP_USER}:${APP_USER}" "${DATA_DIR}" "${LOG_DIR}"
chown root:"${APP_USER}" "${ETC_DIR}"
chmod 750 "${DATA_DIR}" "${LOG_DIR}" "${ETC_DIR}"

echo "[3/6] 同步项目代码至 ${APP_DIR}..."
rsync -a --delete \
  --exclude '.git' \
  --exclude '.env' \
  --exclude 'node_modules' \
  --exclude '__pycache__' \
  --exclude 'test-results' \
  "${SRC_DIR}/" "${APP_DIR}/"
chown -R root:root "${APP_DIR}"
chmod -R a+rX "${APP_DIR}"

echo "[4/6] 初始化课堂凭证与运行环境配置文件..."
CRED_FILE="${ETC_DIR}/credentials.json"
if [[ ! -f "${CRED_FILE}" ]]; then
  cat > "${CRED_FILE}" <<'EOF'
{
  "classes": {
    "class-a": {
      "teacher_token": "teacher2026",
      "students": {
        "student-01": "student01",
        "student-02": "student02"
      }
    }
  }
}
EOF
  chown root:"${APP_USER}" "${CRED_FILE}"
  chmod 640 "${CRED_FILE}"
fi

ENV_FILE="${ETC_DIR}/environment"
if [[ ! -f "${ENV_FILE}" ]]; then
  cat > "${ENV_FILE}" <<EOF
# 智学工坊 AI-Lab 生产演示环境变量（不含 export）
AI_PROVIDER=agentarts
AI_TIMEOUT=60
AI_HINT_PROTECTION=1
AGENTARTS_EXERCISES=all
AGENTARTS_MODEL=DeepSeek-V4.1-Flash-1017
# 请填入华为云 AgentArts 工作流调用地址与运行时 API Key（不带 Bearer 前缀）：
AGENTARTS_WORKFLOW_URL=
AGENTARTS_API_KEY=

# 日志与课堂工作台持久化路径
AI_LOG_FILE=${LOG_DIR}/application.jsonl
AI_CLASSROOM_CONFIG=${CRED_FILE}
AI_CLASSROOM_DB=${DATA_DIR}/classroom.sqlite
EOF
  chown root:"${APP_USER}" "${ENV_FILE}"
  chmod 640 "${ENV_FILE}"
fi

echo "[5/6] 配置 systemd 后台常驻服务..."
cat > /etc/systemd/system/ai-lab.service <<EOF
[Unit]
Description=AI-Lab Programming Tutor (Huawei Cloud AgentArts Demo)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${APP_USER}
Group=${APP_USER}
WorkingDirectory=${APP_DIR}
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=${ENV_FILE}
ExecStart=/usr/bin/python3 -B ${APP_DIR}/app.py --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=${DATA_DIR} ${LOG_DIR}
UMask=0077

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now ai-lab.service
systemctl restart ai-lab.service

echo "[6/6] 配置并重载 Nginx 公开演示反向代理..."
if [[ -d /etc/nginx/sites-enabled ]]; then
  rm -f /etc/nginx/sites-enabled/default
  cp "${APP_DIR}/deploy/nginx-public-demo.conf" /etc/nginx/sites-available/ai-lab.conf
  ln -sf /etc/nginx/sites-available/ai-lab.conf /etc/nginx/sites-enabled/ai-lab.conf
else
  cp "${APP_DIR}/deploy/nginx-public-demo.conf" /etc/nginx/conf.d/ai-lab.conf
fi

nginx -t
systemctl enable --now nginx
systemctl reload nginx

echo ""
echo "================= 部署验收 ================="
sleep 1
curl -fsS http://127.0.0.1:8000/healthz && echo "  <-- 本机服务健康"
PUBLIC_IP="$(curl -fsS --max-time 3 http://169.254.169.254/latest/meta-data/public-ipv4 2>/dev/null || hostname -I | awk '{print $1}')"
echo ""
echo "学生实验台：http://${PUBLIC_IP}/"
echo "课堂工作台：http://${PUBLIC_IP}/teacher"
echo "默认课堂演示凭证：教师 teacher2026 | 学生 student01 / student02"
echo ""
echo "下一步（接入真实华为云 AgentArts）："
echo "  1. 编辑 ${ENV_FILE}，填入 AGENTARTS_WORKFLOW_URL 和 AGENTARTS_API_KEY"
echo "  2. 执行：sudo systemctl restart ai-lab"
echo "  3. 在华为云 ECS 安全组中确认已放行入方向 TCP 80（以及如需 HTTPS 的 443）端口"
