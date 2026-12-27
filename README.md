# 海信爱家 (ha_hisense) Home Assistant 集成

将海信爱家账号下的空调、新风等设备接入 [Home Assistant](https://www.home-assistant.io/)，支持温控、风速、模式与定时等控制。

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![GitHub release](https://img.shields.io/github/v/release/sfairy/ha_hisense)](https://github.com/sfairy/ha_hisense/releases)

## 功能

- 支持设备类型：空调（`climate`）、新风（`fan`）
- UI 配置流程（Config Flow）：账号登录、选择家庭与设备
- 空调：温度、模式、风速等控制
- 新风：开关、风速、模式调节
- 传感器、选择器与按钮实体（状态、定时、强制刷新等）
- 可配置数据刷新间隔

## 安装

### HACS（推荐）

1. 打开 HACS → 集成 → 右上角菜单 → 自定义仓库
2. 仓库地址填写：`https://github.com/sfairy/ha_hisense`
3. 类别选择 **Integration**
4. 搜索「海信爱家」并安装
5. 重启 Home Assistant

也可使用 My 链接（需已安装 HACS）：

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=sfairy&repository=ha_hisense&category=integration)

### 手动安装

1. 将本仓库的 `custom_components/ha_hisense` 目录复制到 Home Assistant 配置目录下的 `custom_components/`
2. 重启 Home Assistant

## 配置

1. 进入 **设置 → 设备与服务 → 添加集成**
2. 搜索 **海信爱家**
3. 输入海信爱家账号与密码
4. 选择家庭与要添加的设备
5. 可在集成选项中调整刷新间隔等配置

## 要求

- Home Assistant ≥ 2024.1.0
- 有效的海信爱家账号及已绑定设备

## 仓库结构

```text
ha_hisense/
├── custom_components/ha_hisense/
│   ├── brand/
│   ├── translations/
│   ├── manifest.json
│   └── ...
├── hacs.json
└── README.md
```

## 免责声明

- 本集成为非官方第三方集成，通过海信爱家相关接口获取与控制设备
- 名称与图标不代表海信官方背书；接口变更可能导致功能异常

## 问题反馈

请在 [GitHub Issues](https://github.com/sfairy/ha_hisense/issues) 提交问题。

## 许可证

[MIT](LICENSE)
