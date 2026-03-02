# daily_sign.py 功能摘要

## 功能简介
这是一个用于京东 (JD.com) 自动签到的脚本，通过调用京东官方 API 完成每日签到任务。

## 主要功能

### 1. **环境变量读取**
- 从环境变量 `JD_COOKIE` 中获取用户的 Cookie 信息，用于身份认证

### 2. **构建 API 请求**
- **功能ID**: `signBeanAct`（签到接口）
- **请求URL**: 调用 `https://api.m.jd.com/` 的京东客户端接口
- **请求方法**: POST

### 3. **模拟移动设备请求**
- 在请求头中设置伪装成安卓设备的用户代理 (User-Agent)
- 版本信息: jdmall Android 10.3.4
- 模拟 okhttp 网络库

### 4. **请求头配置**
- 包含身份认证 Cookie
- 内容类型: `application/x-www-form-urlencoded`
- 缓存控制和连接保持活跃

### 5. **执行签到**
- 发送 POST 请求至京东签到接口
- 打印服务器响应结果

## 使用场景
通常与 GitHub Actions 等自动化工具结合使用，实现自动化定时签到，获取签到奖励。

## 依赖项
- `requests` - 用于发送 HTTP 请求
