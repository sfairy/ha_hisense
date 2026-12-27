"""
海信爱家集成调试工具

此工具用于调试和调试海信爱家设备集成功能。
支持调试空调和新风系统的各种控制功能。
"""
import sys
import os

# 添加当前目录到路径，确保可以导入api模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncio
import aiohttp
import ssl
import logging

# 使用绝对导入避免与标准库select冲突
from api import HiSenseLogin, HiSenseAC, HiSenseFreshAir

logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
_LOGGER = logging.getLogger(__name__)


async def main():
    """主函数，用于调试集成的所有功能"""
    print("=== 海信爱家集成调试工具 ===")
    print("\n请输入登录信息：")
    username = input("用户名: ")
    password = input("密码: ")
    
    ssl_context = ssl.create_default_context()
    ssl_context.check_hostname = False
    ssl_context.verify_mode = ssl.CERT_NONE
    connector = aiohttp.TCPConnector(ssl=ssl_context, force_close=True)
    
    async with aiohttp.ClientSession(connector=connector) as session:
        hisense_login = HiSenseLogin(session=session)
        
        # 登录
        print("\n正在登录...")
        login_result = await hisense_login.login(username, password)
        if not login_result:
            print("登录失败，请检查用户名和密码")
            return
        
        access_token, refresh_token, customer_id = login_result
        print("登录成功！")
        print(f"访问令牌: {access_token}")
        print(f"刷新令牌: {refresh_token}")
        print(f"客户ID: {customer_id}")
        
        # 获取家庭列表
        print("\n正在获取家庭列表...")
        home_id_list = await hisense_login.get_home_id_list(access_token, customer_id=customer_id)
        if not home_id_list:
            print("获取家庭列表失败")
            return
        print(f"家庭列表: {home_id_list}")
        
        # 选择家庭
        if home_id_list:
            print("\n请选择要使用的家庭ID:")
            for i, home_id in enumerate(home_id_list):
                print(f"{i+1}. {home_id}")
            choice = int(input("请输入序号: ")) - 1
            if 0 <= choice < len(home_id_list):
                selected_home_id = home_id_list[choice]
                print(f"已选择家庭ID: {selected_home_id}")
            else:
                print("无效的选择")
                return
        else:
            print("没有找到家庭")
            return
        
        # 获取所有设备
        print("\n正在获取所有设备...")
        all_devices = await hisense_login.get_all_devices(access_token, selected_home_id, customer_id=customer_id)
        if not all_devices:
            print("获取设备列表失败")
            return
        
        # 显示空调设备
        ac_devices = all_devices.get("ac", {})
        if ac_devices:
            print("\n空调设备:")
            for device_id, device_info in ac_devices.items():
                print(f"设备ID: {device_id}, 设备名称: {device_info['deviceTypeName']}, WiFi ID: {device_info['wifiId']}, productCode: {device_info.get('productCode', 'N/A')}")
        else:
            print("\n没有找到空调设备")
        
        # 显示新风设备
        fresh_air_devices = all_devices.get("fresh_air", {})
        if fresh_air_devices:
            print("\n新风设备:")
            for device_id, device_info in fresh_air_devices.items():
                print(f"设备ID: {device_id}, 设备名称: {device_info['deviceTypeName']}, WiFi ID: {device_info['wifiId']}, productCode: {device_info.get('productCode', 'N/A')}")
        else:
            print("\n没有找到新风设备")
        
        # 调试设备控制
        while True:
            print("\n=== 设备控制调试 ===")
            print("1. 空调控制调试")
            print("2. 新风控制调试")
            print("3. 退出")
            choice = input("请输入选择: ")
            
            if choice == "1":
                if not ac_devices:
                    print("没有空调设备可调试")
                    continue
                
                # 选择空调设备
                print("\n请选择要调试的空调设备:")
                for i, (device_id, device_info) in enumerate(ac_devices.items()):
                    print(f"{i+1}. {device_info['deviceTypeName']} (ID: {device_id})")
                device_choice = int(input("请输入序号: ")) - 1
                
                if device_choice < 0 or device_choice >= len(ac_devices):
                    print("无效的设备选择")
                    continue
                
                device_id = list(ac_devices.keys())[device_choice]
                device_info = ac_devices[device_id]
                
                # 创建空调实例
                print(f"创建空调设备实例，device_id: {device_id}")
                ac_device = HiSenseAC(
                    wifi_id=device_info['wifiId'],
                    device_id=device_id,
                    refresh_token=refresh_token,
                    session=session,
                    customer_id=customer_id,
                    home_id=selected_home_id,
                    product_code=device_info.get('productCode', 'hitachi_cat1_ac_default'),
                    access_token=access_token,
                )
                print(f"空调设备 real_device_id: {ac_device.real_device_id}")
                
                # 空调控制菜单
                while True:
                    print("\n=== 空调控制调试 ===")
                    print("1. 开启空调")
                    print("2. 关闭空调")
                    print("3. 设置温度 (16-32°C)")
                    print("4. 设置模式")
                    print("5. 设置风速")
                    print("6. 检查状态")
                    print("7. 添加定时")
                    print("8. 取消定时")
                    print("9. 查看定时")
                    print("10. 检查故障")
                    print("11. 测试状态刷新机制")
                    print("0. 返回")
                    ac_choice = input("请输入选择: ")
                    
                    if ac_choice == "0":
                        break
                    elif ac_choice == "1":
                        print("正在开启空调...")
                        result = await ac_device.turn_on()
                        if result:
                            print("空调已开启")
                            # 显示当前状态
                            status = ac_device.get_status()
                            power = "开启" if status.get("power_on") else "关闭"
                            print(f"当前状态: {power}")
                        else:
                            print("开启空调失败")
                    elif ac_choice == "2":
                        print("正在关闭空调...")
                        result = await ac_device.turn_off()
                        if result:
                            print("空调已关闭")
                            # 显示当前状态
                            status = ac_device.get_status()
                            power = "开启" if status.get("power_on") else "关闭"
                            print(f"当前状态: {power}")
                        else:
                            print("关闭空调失败")
                    elif ac_choice == "3":
                        temperature = input("请输入温度 (16-32): ")
                        try:
                            temp = int(temperature)
                            if 16 <= temp <= 32:
                                print(f"正在设置温度为 {temp}°C...")
                                result = await ac_device.set_temperature(temp)
                                if result:
                                    print("温度已设置")
                                    # 显示当前温度
                                    status = ac_device.get_status()
                                    current_temp = status.get("temperature", "未知")
                                    print(f"当前温度: {current_temp}°C")
                                else:
                                    print("设置温度失败")
                            else:
                                print("温度必须在16-32之间")
                        except ValueError:
                            print("请输入有效的数字")
                    elif ac_choice == "4":
                        print("请选择模式:")
                        print("1. 制热")
                        print("2. 制冷")
                        print("3. 除湿")
                        print("4. 送风")
                        mode_choice = input("请输入选择: ")
                        mode_map = {
                            "1": "heat",
                            "2": "cool",
                            "3": "dry",
                            "4": "fan_only"
                        }
                        if mode_choice in mode_map:
                            mode = mode_map[mode_choice]
                            print(f"正在设置模式为 {mode}...")
                            result = await ac_device.set_hvac_mode(mode)
                            if result:
                                print("模式已设置")
                                # 显示当前模式
                                status = ac_device.get_status()
                                current_mode = status.get("hvac_mode", "未知")
                                print(f"当前模式: {current_mode}")
                            else:
                                print("设置模式失败")
                        else:
                            print("无效的选择")
                    elif ac_choice == "5":
                        print("请选择风速:")
                        print("1. 自动")
                        print("2. 高")
                        print("3. 中")
                        print("4. 低")
                        fan_choice = input("请输入选择: ")
                        fan_map = {
                            "1": "auto",
                            "2": "high",
                            "3": "medium",
                            "4": "low"
                        }
                        if fan_choice in fan_map:
                            fan_mode = fan_map[fan_choice]
                            print(f"正在设置风速为 {fan_mode}...")
                            result = await ac_device.set_fan_mode(fan_mode)
                            if result:
                                print("风速已设置")
                                # 显示当前风速
                                status = ac_device.get_status()
                                current_fan = status.get("fan_mode", "未知")
                                print(f"当前风速: {current_fan}")
                            else:
                                print("设置风速失败")
                        else:
                            print("无效的选择")
                    elif ac_choice == "6":
                        print("正在检查空调状态...")
                        await ac_device.check_status()
                        status = ac_device.get_status()
                        print(f"空调状态: {status}")
                    elif ac_choice == "7":
                        print("添加定时任务（倒计时）")
                        print("请选择倒计时时间:")
                        timer_options = ac_device.get_timer_options()
                        for i, opt in enumerate(timer_options):
                            print(f"{i+1}. {opt}")
                        time_choice = input("请输入序号: ")
                        
                        try:
                            time_idx = int(time_choice) - 1
                            if 0 <= time_idx < len(timer_options):
                                time_str = timer_options[time_idx]
                                
                                # 如果选择"关闭"，则取消所有定时
                                if time_str == "关闭":
                                    print("正在取消所有定时任务...")
                                    result = await ac_device.cancel_countdown_timer()
                                    print("所有定时任务已取消" if result else "取消定时任务失败")
                                    continue
                                
                                hours = float(time_str.replace("小时", ""))
                                
                                # 检查当前设备状态，自动确定定时动作
                                await ac_device.check_status()
                                current_status = ac_device.get_status()
                                current_power = current_status.get("power_on", False)
                                
                                # 根据设备状态自动确定动作：开机->定时关机，关机->定时开机
                                if current_power:
                                    action = "off"
                                    action_str = "关机"
                                else:
                                    action = "on"
                                    action_str = "开机"
                                
                                print(f"当前设备{'开机' if current_power else '关机'}状态，将定时{action_str}")
                                
                                result = await ac_device.start_countdown_timer(hours, action)
                                if result:
                                    print(f"定时任务已添加，将在{time_str}后{action_str}")
                                else:
                                    print("添加定时任务失败")
                            else:
                                print("无效的选择")
                        except ValueError:
                            print("请输入有效的数字")
                    elif ac_choice == "8":
                        print("正在取消所有定时任务...")
                        result = await ac_device.cancel_countdown_timer()
                        print("所有定时任务已取消" if result else "取消定时任务失败")
                    elif ac_choice == "9":
                        print("正在获取定时列表...")
                        timers = await ac_device.get_timer_list()
                        if timers and "cloudTimers" in timers and timers["cloudTimers"]:
                            print("定时任务列表:")
                            for timer in timers["cloudTimers"]:
                                # 空调定时任务字段名与新风不同
                                timer_id = timer.get("cloudTimerId", "--")
                                date = timer.get("timerCycleDays", "--")
                                
                                # 从 timerCycleDetail 中获取时间和动作
                                time_point = "--"
                                action_str = "未知"
                                timer_cycle_detail = timer.get("timerCycleDetail", [])
                                if timer_cycle_detail and len(timer_cycle_detail) > 0:
                                    detail = timer_cycle_detail[0]
                                    time_point = detail.get("timePoint", "--")
                                    actions = detail.get("actions", [])
                                    if actions and len(actions) > 0:
                                        action_params = actions[0].get("params", {})
                                        on_and_off = action_params.get("onAndOff", {})
                                        power_value = on_and_off.get("value", "0")
                                        action_str = "开机" if power_value == "1" else "关机"
                                
                                print(f"  ID: {timer_id}, 时间: {date} {time_point}, 动作: {action_str}")
                        else:
                            print("没有定时任务")
                    elif ac_choice == "10":
                        print("正在检查空调故障...")
                        await ac_device.check_status()
                        if ac_device.has_fault():
                            fault_info = ac_device.get_fault_info()
                            print("⚠️ 检测到故障:")
                            print(f"  故障代码: {fault_info['fault_code']}")
                            print(f"  中央空调故障: {fault_info['fault_central_ac']}")
                            print(f"  通风故障: {fault_info['ventilation_fault']}")
                        else:
                            print("✅ 设备正常，无故障")
                    elif ac_choice == "11":
                        print("测试状态刷新机制...")
                        print("当前状态:")
                        status1 = ac_device.get_status()
                        print(f"  电源: {'开启' if status1.get('power_on', False) else '关闭'}")
                        print(f"  模式: {status1.get('hvac_mode', '未知')}")
                        print(f"  温度: {status1.get('temperature', '未知')}°C")
                        print(f"  风速: {status1.get('fan_mode', '未知')}")
                        
                        # 模拟状态变化
                        print("\n模拟状态变化...")
                        ac_device.status['power_on'] = not status1.get('power_on', False)
                        ac_device.status['temperature'] = 24
                        
                        print("修改后状态:")
                        status2 = ac_device.get_status()
                        print(f"  电源: {'开启' if status2.get('power_on', False) else '关闭'}")
                        print(f"  温度: {status2.get('temperature', '未知')}°C")
                        
                        # 测试状态刷新
                        print("\n刷新设备状态...")
                        await ac_device.check_status()
                        status3 = ac_device.get_status()
                        print("刷新后状态:")
                        print(f"  电源: {'开启' if status3.get('power_on', False) else '关闭'}")
                        print(f"  模式: {status3.get('hvac_mode', '未知')}")
                        print(f"  温度: {status3.get('temperature', '未知')}°C")
                        print(f"  风速: {status3.get('fan_mode', '未知')}")
                    else:
                        print("无效的选择")
            
            elif choice == "2":
                if not fresh_air_devices:
                    print("没有新风设备可调试")
                    continue
                
                # 选择新风设备
                print("\n请选择要调试的新风设备:")
                for i, (device_id, device_info) in enumerate(fresh_air_devices.items()):
                    print(f"{i+1}. {device_info['deviceTypeName']} (ID: {device_id})")
                device_choice = int(input("请输入序号: ")) - 1
                
                if device_choice < 0 or device_choice >= len(fresh_air_devices):
                    print("无效的设备选择")
                    continue
                
                device_id = list(fresh_air_devices.keys())[device_choice]
                device_info = fresh_air_devices[device_id]
                
                # 创建新风设备实例
                print(f"创建新风设备实例，device_id: {device_id}")
                fresh_air_device = HiSenseFreshAir(
                    wifi_id=device_info['wifiId'],
                    device_id=device_id,
                    refresh_token=refresh_token,
                    session=session,
                    customer_id=customer_id,
                    home_id=selected_home_id,
                    product_code=device_info.get('productCode', 'hitachiDcFs'),
                    access_token=access_token,
                )
                print(f"新风设备 real_device_id: {fresh_air_device.real_device_id}")
                
                # 新风控制菜单
                while True:
                    print("\n=== 新风控制调试 ===")
                    print("1. 开启新风")
                    print("2. 关闭新风")
                    print("3. 设置模式")
                    print("4. 设置风速")
                    print("5. 检查状态")
                    print("6. 添加定时")
                    print("7. 取消定时")
                    print("8. 查看定时")
                    print("9. 检查故障")
                    print("10. 测试状态刷新机制")
                    print("0. 返回")
                    fa_choice = input("请输入选择: ")
                    
                    if fa_choice == "0":
                        break
                    elif fa_choice == "1":
                        print("正在开启新风...")
                        result = await fresh_air_device.turn_on()
                        if result:
                            print("新风已开启")
                            # 显示当前状态
                            status = fresh_air_device.get_status()
                            power = "开启" if status.get("power_on") else "关闭"
                            print(f"当前状态: {power}")
                        else:
                            print("开启新风失败")
                    elif fa_choice == "2":
                        print("正在关闭新风...")
                        result = await fresh_air_device.turn_off()
                        if result:
                            print("新风已关闭")
                            # 显示当前状态
                            status = fresh_air_device.get_status()
                            power = "开启" if status.get("power_on") else "关闭"
                            print(f"当前状态: {power}")
                        else:
                            print("关闭新风失败")
                    elif fa_choice == "3":
                        print("请选择模式:")
                        print("1. 节能")
                        print("2. 循环")
                        print("3. 通风")
                        print("4. 智能")
                        mode_choice = input("请输入选择: ")
                        mode_map = {
                            "1": 0,
                            "2": 1,
                            "3": 2,
                            "4": 3
                        }
                        mode_name_map = {
                            "1": "节能",
                            "2": "循环",
                            "3": "通风",
                            "4": "智能"
                        }
                        if mode_choice in mode_map:
                            mode_id = mode_map[mode_choice]
                            mode_name = mode_name_map[mode_choice]
                            print(f"正在设置模式为 {mode_name}...")
                            result = await fresh_air_device.set_mode(mode_id)
                            if result:
                                print("模式已设置")
                                # 显示当前模式
                                status = fresh_air_device.get_status()
                                current_mode = status.get("mode", "未知")
                                print(f"当前模式: {current_mode}")
                            else:
                                print("设置模式失败")
                        else:
                            print("无效的选择")
                    elif fa_choice == "4":
                        print("请选择风速:")
                        print("0. 自动")
                        print("1. 微风")
                        print("2. 超低")
                        print("3. 低风")
                        print("4. 中风")
                        print("5. 高风")
                        print("6. 超高")
                        speed_choice = input("请输入选择: ")
                        speed_map = {
                            "0": 0,
                            "1": 1,
                            "2": 2,
                            "3": 3,
                            "4": 4,
                            "5": 5,
                            "6": 6
                        }
                        speed_name_map = {
                            "0": "自动",
                            "1": "微风",
                            "2": "超低",
                            "3": "低风",
                            "4": "中风",
                            "5": "高风",
                            "6": "超高"
                        }
                        if speed_choice in speed_map:
                            speed_id = speed_map[speed_choice]
                            speed_name = speed_name_map[speed_choice]
                            print(f"正在设置风速为 {speed_name}...")
                            result = await fresh_air_device.set_fan_speed(speed_id)
                            if result:
                                print("风速已设置")
                                # 显示当前风速
                                status = fresh_air_device.get_status()
                                fan_speed = status.get("fan_speed", "未知")
                                print(f"当前风速: {fan_speed}")
                            else:
                                print("设置风速失败")
                        else:
                            print("无效的选择")
                    elif fa_choice == "5":
                        print("正在检查新风状态...")
                        await fresh_air_device.check_status()
                        status = fresh_air_device.get_status()
                        print(f"新风状态: {status}")
                    elif fa_choice == "6":
                        print("添加定时任务（倒计时）")
                        print("请选择倒计时时间:")
                        timer_options = fresh_air_device.get_timer_options()
                        for i, opt in enumerate(timer_options):
                            print(f"{i+1}. {opt}")
                        time_choice = input("请输入序号: ")
                        
                        try:
                            time_idx = int(time_choice) - 1
                            if 0 <= time_idx < len(timer_options):
                                time_str = timer_options[time_idx]
                                
                                # 如果选择"关闭"，则取消所有定时
                                if time_str == "关闭":
                                    print("正在取消所有定时任务...")
                                    result = await fresh_air_device.cancel_countdown_timer()
                                    print("所有定时任务已取消" if result else "取消定时任务失败")
                                    continue
                                
                                hours = float(time_str.replace("小时", ""))
                                
                                # 检查当前设备状态，自动确定定时动作
                                await fresh_air_device.check_status()
                                current_status = fresh_air_device.get_status()
                                current_power = current_status.get("power_on", False)
                                
                                # 根据设备状态自动确定动作：开机->定时关机，关机->定时开机
                                if current_power:
                                    action = "off"
                                    action_str = "关机"
                                else:
                                    action = "on"
                                    action_str = "开机"
                                
                                print(f"当前设备{'开机' if current_power else '关机'}状态，将定时{action_str}")
                                
                                result = await fresh_air_device.start_countdown_timer(hours, action)
                                if result:
                                    print(f"定时任务已添加，将在{time_str}后{action_str}")
                                else:
                                    print("添加定时任务失败")
                            else:
                                print("无效的选择")
                        except ValueError:
                            print("请输入有效的数字")
                    elif fa_choice == "7":
                        print("正在取消所有定时任务...")
                        result = await fresh_air_device.cancel_countdown_timer()
                        print("所有定时任务已取消" if result else "取消定时任务失败")
                    elif fa_choice == "8":
                        print("正在获取定时列表...")
                        timers = await fresh_air_device.get_timer_list()
                        if timers:
                            print("定时任务信息:")
                            for timer_id, timer_info in timers.items():
                                if "remainTime" in timer_info:
                                    remain_time = timer_info.get("remainTime", "--")
                                    action = timer_info.get("action", "--")
                                    action_str = "开机" if action == "on" else "关机"
                                    print(f"  剩余时间: {remain_time}小时, 动作: {action_str}")
                                else:
                                    date = timer_info.get("date", "--")
                                    time_point = timer_info.get("timePoint", "--")
                                    action = timer_info.get("action", "--")
                                    action_str = "开机" if action == "on" else "关机"
                                    print(f"  ID: {timer_id}, 时间: {date} {time_point}, 动作: {action_str}")
                        else:
                            print("没有定时任务")
                    elif fa_choice == "9":
                        print("正在检查新风故障...")
                        await fresh_air_device.check_status()
                        if fresh_air_device.has_fault():
                            fault_info = fresh_air_device.get_fault_info()
                            print("⚠️ 检测到故障:")
                            print(f"  故障代码: {fault_info['fault_code']}")
                            print(f"  中央新风故障: {fault_info['fault_central_fs']}")
                        else:
                            print("✅ 设备正常，无故障")
                    elif fa_choice == "10":
                        print("测试状态刷新机制...")
                        print("当前状态:")
                        status1 = fresh_air_device.get_status()
                        print(f"  电源: {'开启' if status1.get('power_on', False) else '关闭'}")
                        print(f"  模式: {status1.get('mode', '未知')}")
                        print(f"  风速: {status1.get('fan_speed', '未知')}")
                        
                        # 模拟状态变化
                        print("\n模拟状态变化...")
                        fresh_air_device.status['power_on'] = not status1.get('power_on', False)
                        fresh_air_device.status['fan_speed'] = 3  # 低风
                        
                        print("修改后状态:")
                        status2 = fresh_air_device.get_status()
                        print(f"  电源: {'开启' if status2.get('power_on', False) else '关闭'}")
                        print(f"  风速: {status2.get('fan_speed', '未知')}")
                        
                        # 测试状态刷新
                        print("\n刷新设备状态...")
                        await fresh_air_device.check_status()
                        status3 = fresh_air_device.get_status()
                        print("刷新后状态:")
                        print(f"  电源: {'开启' if status3.get('power_on', False) else '关闭'}")
                        print(f"  模式: {status3.get('mode', '未知')}")
                        print(f"  风速: {status3.get('fan_speed', '未知')}")
                    else:
                        print("无效的选择")
            
            elif choice == "3":
                print("退出调试工具")
                break
            else:
                print("无效的选择")


if __name__ == "__main__":
    asyncio.run(main())
