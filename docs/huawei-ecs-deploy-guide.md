# 华为云 ECS 公网在线演示环境部署指南（从零开通到上线）

本指南面向华为 ICT 创新赛在线演示场景，指导你从零在华为云开通一台轻量 Linux ECS，并通过一键脚本部署 **智学工坊 AI-Lab**（学生实验台 + `/teacher` 课堂工作台 + 全部 28 题 AgentArts 云端辅导 + 防刷限流保护），让评委通过公网链接或二维码免密直达体验。

---

## 第一步：在华为云开通 ECS 云服务器

1. 登录 [华为云控制台](https://console.huaweicloud.com/)，进入 **弹性云服务器 ECS**（或 **云耀云服务器 L 实例**，价格更低，学生/大赛代金券均可抵扣）。
2. 推荐基础配置（AI-Lab 为零第三方依赖的 Python 标准库服务，资源占用极低）：
   - **区域**：建议选择与你的 AgentArts 工作流同区域（如「华北-北京四」或「华东-上海一」），可进一步降低云端调用延迟。
   - **规格**：`2 vCPU / 2 GiB` 或 `2 vCPU / 4 GiB`（最低 `1 vCPU / 1 GiB` 也可流畅运行）。
   - **镜像**：公共镜像 → **Ubuntu 22.04 server 64bit**（或 Huawei Cloud EulerOS 2.0）。
   - **公网 IP**：勾选「现在购买」弹性公网 IP（EIP），按流量计费（选 `5 Mbps` 峰值带宽即可，演示几乎不花钱）。
   - **安全组**：确保入方向放行以下端口：
     - `TCP 22`（SSH 远程连接）
     - `TCP 80`（HTTP 公网访问）
     - `TCP 443`（可选，后续绑定域名配 HTTPS 时使用）
   - **登录凭证**：设置 `root` 密码（或密钥对）并记住。
3. 开通完成后，在 ECS 列表复制你的 **弹性公网 IP**（下文用 `<你的ECS公网IP>` 代替）。

---

## 第二步：上传代码到 ECS

打开本机 PowerShell（在项目根目录 `f:\GPT\华为ict` 下），二选一：

### 方式 A：直接从 GitHub 克隆（推荐，需先将本地最新代码 push 到 GitHub）
```bash
ssh root@<你的ECS公网IP>
git clone https://github.com/wudibaolongzs/AI-Lab.git /tmp/AI-Lab
```

### 方式 B：直接从本机打包上传（无需先 push，直接部署本机最新优化版）
在本机 PowerShell 执行：
```powershell
tar --exclude=.git --exclude=.env --exclude=node_modules --exclude=__pycache__ --exclude=test-results -czf ai-lab-deploy.tar.gz .
scp ai-lab-deploy.tar.gz root@<你的ECS公网IP>:/tmp/
```
然后 SSH 登录 ECS 解压：
```bash
ssh root@<你的ECS公网IP>
mkdir -p /tmp/AI-Lab && tar -xzf /tmp/ai-lab-deploy.tar.gz -C /tmp/AI-Lab
```

---

## 第三步：一键部署上线

在 ECS 终端执行项目内置的一键脚本：

```bash
cd /tmp/AI-Lab
sudo bash deploy/ecs-oneclick-deploy.sh
```

脚本会自动完成以下全部工作：
- 安装 `python3`、`nginx`、`curl`、`rsync`
- 创建最小权限系统用户 `ai-lab` 与运行目录 `/opt/ai-lab`
- 写入带 SSE 防缓冲优化（`proxy_buffering off`）的公开演示 Nginx 配置
- 配置 `systemd` 后台常驻服务 `ai-lab.service`（开机自启、异常 3 秒自动拉起）
- 默认开启防刷保护 `AI_HINT_PROTECTION=1`（300 秒结果缓存、60 秒 6 次频控、并发 2、熔断器）与全部 28 题云端范围 `AGENTARTS_EXERCISES=all`
- 初始化课堂演示凭证（教师 `teacher2026`、学生 `student01` / `student02`）

---

## 第四步：填入华为云 AgentArts 凭据并重启

1. 编辑服务器上的环境文件（权限 `640`，仓库外保存，绝不暴露给公网）：
   ```bash
   sudo nano /etc/ai-lab/environment
   ```
2. 将本机 `.env` 中的 `AGENTARTS_WORKFLOW_URL` 与 `AGENTARTS_API_KEY` 粘贴进去（Key 不带 `Bearer ` 前缀），保存退出（`Ctrl+O` → `Enter` → `Ctrl+X`）。
3. 重启服务让配置生效：
   ```bash
   sudo systemctl restart ai-lab
   sudo systemctl status ai-lab
   ```

---

## 第五步：公网验收检查

在手机或电脑浏览器直接打开：
- **学生实验台**：`http://<你的ECS公网IP>/`
- **课堂工作台**：`http://<你的ECS公网IP>/teacher`

核对以下 4 项即完成公网验收：
1. 页面右上角状态徽章显示 **「华为云 AgentArts 就绪」**，点开弹窗确认云端覆盖 **全部 28 道本地教学题** 且 **护栏保护已开启**。
2. 在「计算列表平均值」点击 **运行测试** → 点击 **查看第 1 步提示**，确认能看到 **SSE 四步实时进度条** 逐阶推进并取得真实 `AgentArts` 提示与 `执行编号`。
3. 点击 **带本题向教师求助**，确认自动跳转 `/teacher` 并切至学生身份，输入 `student01` 登录可自动预填求助表单。
4. 切换教师身份输入 `teacher2026` 登录，确认可发布任务与回复求助。

---

## 进阶（可选）：升级域名 + 免费 HTTPS

如果你有已备案域名（如 `ailab.example.com`）解析到该 ECS 公网 IP，执行两行命令即可自动升级全站 HTTPS：

```bash
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d ailab.example.com
```

## 常用运维命令

```bash
# 查看实时运行日志（已脱敏，不含源码与密钥）
sudo journalctl -u ai-lab -f

# 查看提示调用与耗时统计汇总
python3 -B /opt/ai-lab/tools/monitor.py /var/log/ai-lab/application.jsonl

# 停止对外演示（赛后释放或暂停时）
sudo systemctl stop ai-lab nginx
```
