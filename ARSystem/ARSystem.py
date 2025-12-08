''' ...
gst-launch-1.0 udpsrc port=1234 ! "application/x-rtp, payload=96" ! rtph264depay ! avdec_h264 ! videoconvert ! videoscale ! autovideosink
'''

import asyncio
import os
import time

import websockets
import json
import dearpygui.dearpygui as dpg
import threading
from datetime import datetime
from os import system
import socket

# Глобальные переменные
ip = "10.148.11.228"
port = 1233
aruco = 1

# UDP переменные
udp_ip = "0.0.0.0"
udp_port = 5000
udp_socket = None
udp_listening = False

# Система участников
current_participant = None  # Текущий подключенный участник (например, "ARSystem1")
participant_number = 1  # Номер участника для подключения

X_pos = 0
Y_pos = 0
G_pos = 0
rotate = 0

blue = 0
red = 0
green = 255

size = 1

text_in = "HELLO"
object_type = 1
obj = "1 - Text"
figure_id = 1
command = 1

websocket_connection = None
is_connected = False


# Логирование
def log_message(message):
    timestamp = datetime.now().strftime("%H:%M:%S")
    current_log = dpg.get_value("log_text")
    new_log = f"[{timestamp}] {message}\n{current_log}"
    lines = new_log.split('\n')
    if len(lines) > 50:
        lines = lines[:50]
    dpg.set_value("log_text", '\n'.join(lines))


# UDP лог (отдельный)
def log_udp_message(message):
    timestamp = datetime.now().strftime("%H:%M:%S")
    current_log = dpg.get_value("udp_log_text")
    new_log = f"[{timestamp}] {message}\n{current_log}"
    lines = new_log.split('\n')
    if len(lines) > 30:
        lines = lines[:30]
    dpg.set_value("udp_log_text", '\n'.join(lines))


# Создание сообщения
def create_param_msg():
    param_msg = {
        "id": 111,
        "method": "arucoEdit",
        "params": {
            "aruco_id": aruco,
            "type": object_type,
            "figure_id": figure_id,
            "command": command,
            "coordinates": [X_pos / 1000, Y_pos / 1000, G_pos / 1000],
            "ZYX_Euler": [rotate, 0, 0],
            "color": [blue, green, red],
            "background_color": [211, 210, 210],
            "text": text_in.replace('\\n', '\n'),
            "scale": float(size),
            "frame_origin": [0.03, 0.02, 0.01],
            "marker_length_m": 0.035
        }
    }
    return param_msg


# Функция для обработки UDP команды и автоматической отправки
def process_udp_command(json_data):
    global aruco, X_pos, Y_pos, G_pos, rotate, object_type, command
    global red, green, blue, size, text_in, figure_id, obj

    try:
        # Извлекаем данные из JSON
        aruco = int(json_data.get("N", aruco))
        X_pos = float(json_data.get("X", X_pos))
        Y_pos = float(json_data.get("Y", Y_pos))
        G_pos = float(json_data.get("G", G_pos))
        rotate = float(json_data.get("V", rotate))

        object_type = int(json_data.get("T", object_type))
        command = int(json_data.get("D0", command))

        red = int(json_data.get("L1", red))
        green = int(json_data.get("L2", green))
        blue = int(json_data.get("L3", blue))

        size = float(json_data.get("L4", size))
        figure_id = int(json_data.get("P", figure_id))
        text_in = json_data.get("Text", text_in)

        # Обновляем obj для отображения типа
        type_mapping = {
            1: "1 - Text",
            2: "2 - Arrow",
            3: "3 - Diamond",
            4: "4 - Cross",
            5: "5 - Exclamation",
            6: "6 - Question"
        }
        obj = type_mapping.get(object_type, "1 - Text")

        # Обновляем GUI элементы
        dpg.set_value("aruco_input", aruco)
        dpg.set_value("x_input", X_pos)
        dpg.set_value("y_input", Y_pos)
        dpg.set_value("g_input", G_pos)
        dpg.set_value("rotate_input", rotate)

        dpg.set_value("type_combo", obj)
        dpg.set_value("command_combo", "Edit" if command == 1 else "Delete")

        dpg.set_value("red_input", red)
        dpg.set_value("green_input", green)
        dpg.set_value("blue_input", blue)
        update_color_preview()

        dpg.set_value("size_input", size)
        dpg.set_value("figure_id_input", figure_id)
        dpg.set_value("text_input", text_in)

        log_udp_message(f"Command processed: Aruco={aruco}, Type={obj}, FigID={figure_id}")

        # Автоматически отправляем команду, если подключены к WebSocket
        if is_connected:
            thread = threading.Thread(target=lambda: asyncio.run(send_message()), daemon=True)
            thread.start()
            log_udp_message("Auto-sending to WebSocket...")
        else:
            log_udp_message("WebSocket not connected - command not sent")

    except Exception as e:
        log_udp_message(f"Error processing UDP command: {e}")


# UDP прослушивание
def udp_listener():
    global udp_socket, udp_listening

    try:
        udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        udp_socket.bind((udp_ip, udp_port))
        udp_socket.settimeout(1.0)

        log_udp_message(f"UDP listener started on {udp_ip}:{udp_port}")
        log_message(f"UDP listener started on {udp_ip}:{udp_port}")

        dpg.set_value("udp_status_text", f"UDP Status: Listening on {udp_port}")
        dpg.configure_item("udp_status_text", color=(0, 255, 0))
        dpg.configure_item("start_udp_btn", enabled=False)
        dpg.configure_item("stop_udp_btn", enabled=True)

        while udp_listening:
            try:
                data, addr = udp_socket.recvfrom(4096)
                message = data.decode('utf-8', errors='ignore')

                # Попытка распарсить JSON и обработать команду
                try:
                    json_data = json.loads(message)
                    robot_name = json_data.get('robot_name', '')

                    log_udp_message(f"From {addr[0]}:{addr[1]} - {robot_name}")

                    # Проверяем, соответствует ли участник текущему подключенному
                    if current_participant is None:
                        log_udp_message(f"⚠ No participant connected. Packet from '{robot_name}' ignored.")
                    elif robot_name == current_participant:
                        log_udp_message(f"✓ Packet from '{robot_name}' - PROCESSING")
                        process_udp_command(json_data)
                    else:
                        log_udp_message(f"✗ Packet from '{robot_name}' ignored (waiting for '{current_participant}')")

                except json.JSONDecodeError:
                    log_udp_message(f"Received non-JSON data from {addr[0]}:{addr[1]}")

            except socket.timeout:
                continue
            except Exception as e:
                if udp_listening:
                    log_udp_message(f"Error receiving data: {e}")

    except Exception as e:
        log_udp_message(f"UDP listener error: {e}")
        log_message(f"UDP listener error: {e}")
    finally:
        if udp_socket:
            udp_socket.close()
        udp_listening = False

        dpg.set_value("udp_status_text", "UDP Status: Stopped")
        dpg.configure_item("udp_status_text", color=(255, 0, 0))
        dpg.configure_item("start_udp_btn", enabled=True)
        dpg.configure_item("stop_udp_btn", enabled=False)

        log_udp_message("UDP listener stopped")
        log_message("UDP listener stopped")


# Асинхронная функция для WebSocket
async def websocket_handler():
    global websocket_connection, is_connected
    uri = f"ws://{ip}:{port}"

    try:
        async with websockets.connect(uri) as websocket:
            websocket_connection = websocket
            is_connected = True

            dpg.set_value("status_text", "Status: Connected")
            dpg.configure_item("status_text", color=(0, 255, 0))
            dpg.configure_item("connect_btn", enabled=False)
            dpg.configure_item("disconnect_btn", enabled=True)
            dpg.configure_item("send_btn", enabled=True)

            start_msg = {"id": 1, "method": "startStream"}
            await websocket.send(json.dumps(start_msg, ensure_ascii=False))
            log_message(f"Connected to {uri}")
            log_message("Sent startStream command")
            time.sleep(2)
            #log_message("Start AR")
            #os.system('gst-launch-1.0 udpsrc port=1234 ! "application/x-rtp, payload=96" ! rtph264depay ! avdec_h264 ! '
            #          'videoconvert ! videoscale ! autovideosink')

            while is_connected:
                await asyncio.sleep(0.1)

    except Exception as e:
        log_message(f"Connection error: {e}")
        is_connected = False
        websocket_connection = None

        dpg.set_value("status_text", "Status: Disconnected")
        dpg.configure_item("status_text", color=(255, 0, 0))
        dpg.configure_item("connect_btn", enabled=True)
        dpg.configure_item("disconnect_btn", enabled=False)
        dpg.configure_item("send_btn", enabled=False)


# Отправка сообщения
async def send_message():
    global websocket_connection

    if websocket_connection and is_connected:
        try:
            param_msg = create_param_msg()
            await websocket_connection.send(json.dumps(param_msg, ensure_ascii=False))
            log_message(json.dumps(param_msg, ensure_ascii=False))
            log_message(f"Sent: Type={obj}, ID={figure_id}, Command={'Edit' if command == 1 else 'Delete'}")
        except Exception as e:
            log_message(f"Error sending message: {e}")
    else:
        log_message("Not connected to WebSocket")


# Запуск WebSocket в отдельном потоке
def start_websocket_thread():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(websocket_handler())
    loop.close()


# Callbacks для GUI
def update_ip_callback():
    global ip
    ip = dpg.get_value("ip_input")
    log_message(f"IP updated: {ip}")


def update_port_callback():
    global port
    port = dpg.get_value("port_input")
    log_message(f"Port updated: {port}")


def update_aruco_callback():
    global aruco
    aruco = dpg.get_value("aruco_input")
    log_message(f"Aruco ID updated: {aruco}")


def update_udp_ip_callback():
    global udp_ip
    udp_ip = dpg.get_value("udp_ip_input")
    log_message(f"UDP IP updated: {udp_ip}")


def update_udp_port_callback():
    global udp_port
    udp_port = dpg.get_value("udp_port_input")
    log_message(f"UDP Port updated: {udp_port}")


def update_participant_number_callback():
    global participant_number
    participant_number = dpg.get_value("participant_input")


def connect_participant_callback():
    global current_participant
    participant_number = dpg.get_value("participant_input")
    current_participant = f"ARSystem{participant_number}"

    dpg.set_value("participant_status_text", f"Connected: {current_participant}")
    dpg.configure_item("participant_status_text", color=(0, 255, 0))

    log_message(f"Participant connected: {current_participant}")
    log_udp_message(f"Now accepting packets from: {current_participant}")


def disconnect_participant_callback():
    global current_participant
    old_participant = current_participant
    current_participant = None

    dpg.set_value("participant_status_text", "No participant connected")
    dpg.configure_item("participant_status_text", color=(255, 100, 0))

    log_message(f"Participant disconnected: {old_participant}")
    log_udp_message("No participant connected - all packets will be ignored")


def update_x_callback():
    global X_pos
    X_pos = dpg.get_value("x_input")


def update_y_callback():
    global Y_pos
    Y_pos = dpg.get_value("y_input")


def update_g_callback():
    global G_pos
    G_pos = dpg.get_value("g_input")


def update_rotate_callback():
    global rotate
    rotate = dpg.get_value("rotate_input")


def update_red_callback():
    global red
    red = dpg.get_value("red_input")
    update_color_preview()


def update_green_callback():
    global green
    green = dpg.get_value("green_input")
    update_color_preview()


def update_blue_callback():
    global blue
    blue = dpg.get_value("blue_input")
    update_color_preview()


def update_color_preview():
    dpg.configure_item("color_preview", fill=(red, green, blue))


def update_size_callback():
    global size
    size = dpg.get_value("size_input")


def update_text_callback():
    global text_in
    text_in = dpg.get_value("text_input")


def update_type_callback():
    global object_type
    global obj
    nums = {
        "1 - Text": 1,
        "2 - Arrow": 2,
        "3 - Diamond": 3,
        "4 - Cross": 4,
        "5 - Exclamation": 5,
        "6 - Question": 6
    }
    object_type = nums[dpg.get_value("type_combo")]
    obj = dpg.get_value("type_combo")


def update_figure_id_callback():
    global figure_id
    figure_id = dpg.get_value("figure_id_input")


def update_command_callback():
    global command
    command = 1 if dpg.get_value("command_combo") == "Edit" else 0


def connect_callback():
    global is_connected
    if not is_connected:
        thread = threading.Thread(target=start_websocket_thread, daemon=True)
        thread.start()
        log_message("Connecting...")


def disconnect_callback():
    global is_connected
    if is_connected:
        is_connected = False
        log_message("Disconnecting...")


def start_udp_callback():
    global udp_listening
    if not udp_listening:
        update_udp_ip_callback()
        update_udp_port_callback()

        udp_listening = True
        thread = threading.Thread(target=udp_listener, daemon=True)
        thread.start()


def stop_udp_callback():
    global udp_listening
    if udp_listening:
        udp_listening = False
        log_message("Stopping UDP listener...")


def send_callback():
    if is_connected:
        update_x_callback()
        update_y_callback()
        update_g_callback()
        update_rotate_callback()
        update_red_callback()
        update_green_callback()
        update_blue_callback()
        update_size_callback()
        update_text_callback()

        thread = threading.Thread(target=lambda: asyncio.run(send_message()), daemon=True)
        thread.start()
    else:
        log_message("Not connected!")


def clear_log_callback():
    dpg.set_value("log_text", "Log cleared.")


def clear_udp_log_callback():
    dpg.set_value("udp_log_text", "UDP Log cleared.")


# Создание GUI
dpg.create_context()

with dpg.window(label="WebSocket AR Controller", tag="main_window", width=1400, height=900):
    # Верхняя панель - Подключение
    with dpg.group(horizontal=True):
        # WebSocket соединение
        with dpg.child_window(width=600, height=180):
            dpg.add_text("WebSocket Connection", color=(100, 200, 255))
            dpg.add_separator()

            with dpg.group(horizontal=True):
                dpg.add_input_text(label="IP Address", default_value=ip, tag="ip_input",
                                   callback=update_ip_callback, width=200)
                dpg.add_input_int(label="Port", default_value=port, tag="port_input",
                                  callback=update_port_callback, width=150)

            dpg.add_input_int(label="Aruco ID", default_value=aruco, tag="aruco_input",
                              callback=update_aruco_callback, width=150)

            dpg.add_text("Status: Disconnected", tag="status_text", color=(255, 0, 0))

            with dpg.group(horizontal=True):
                dpg.add_button(label="Connect", tag="connect_btn", callback=connect_callback, width=180)
                dpg.add_button(label="Disconnect", tag="disconnect_btn", callback=disconnect_callback,
                               width=180, enabled=False)

        # UDP прослушивание + Участники
        with dpg.child_window(width=580, height=180):
            dpg.add_text("UDP Listener & Participants", color=(255, 200, 100))
            dpg.add_separator()

            with dpg.group(horizontal=True):
                dpg.add_input_text(label="Listen IP", default_value=udp_ip, tag="udp_ip_input",
                                   callback=update_udp_ip_callback, width=150)
                dpg.add_input_int(label="UDP Port", default_value=udp_port, tag="udp_port_input",
                                  callback=update_udp_port_callback, width=120)

            dpg.add_text("UDP Status: Stopped", tag="udp_status_text", color=(255, 0, 0))

            with dpg.group(horizontal=True):
                dpg.add_button(label="Start UDP", tag="start_udp_btn",
                               callback=start_udp_callback, width=130)
                dpg.add_button(label="Stop UDP", tag="stop_udp_btn",
                               callback=stop_udp_callback, width=130, enabled=False)

            dpg.add_separator()

            # Система участников
            with dpg.group(horizontal=True):
                dpg.add_input_int(label="Participant №", default_value=participant_number,
                                  tag="participant_input", callback=update_participant_number_callback,
                                  width=100, min_value=1, max_value=99)
                dpg.add_button(label="Connect", callback=connect_participant_callback, width=90)
                dpg.add_button(label="Disconnect", callback=disconnect_participant_callback, width=90)

            dpg.add_text("No participant connected", tag="participant_status_text", color=(255, 100, 0))

    # Кнопка отправки
    with dpg.group(horizontal=True):
        dpg.add_button(label="Send Message", tag="send_btn", callback=send_callback,
                       width=1180, height=40, enabled=False)

    # Средняя панель - Параметры объекта
    with dpg.group(horizontal=True):
        # Левая колонка - Позиция и поворот
        with dpg.child_window(width=400, height=350):
            dpg.add_text("Position & Rotation", color=(255, 200, 100))
            dpg.add_separator()

            dpg.add_input_float(label="X Position (mm)", default_value=X_pos, tag="x_input",
                                callback=update_x_callback, width=200)
            dpg.add_input_float(label="Y Position (mm)", default_value=Y_pos, tag="y_input",
                                callback=update_y_callback, width=200)
            dpg.add_input_float(label="Z Position (mm)", default_value=G_pos, tag="g_input",
                                callback=update_g_callback, width=200)
            dpg.add_input_float(label="Rotation (degrees)", default_value=rotate, tag="rotate_input",
                                callback=update_rotate_callback, width=200)

            dpg.add_spacing(count=2)
            dpg.add_text("Object Settings", color=(255, 200, 100))
            dpg.add_separator()

            dpg.add_combo(label="Object Type", items=[
                "1 - Text", "2 - Arrow", "3 - Diamond",
                "4 - Cross", "5 - Exclamation", "6 - Question"
            ], default_value="1 - Text", tag="type_combo",
                          callback=update_type_callback, width=200)

            dpg.add_input_int(label="Figure ID (0-20)", default_value=figure_id, tag="figure_id_input",
                              callback=update_figure_id_callback, min_value=0, max_value=20, width=200)

            dpg.add_combo(label="Command", items=["Edit", "Delete"],
                          default_value="Edit", tag="command_combo",
                          callback=update_command_callback, width=200)

        # Средняя колонка - Цвет
        with dpg.child_window(width=400, height=350):
            dpg.add_text("Color Settings", color=(255, 100, 200))
            dpg.add_separator()

            dpg.add_slider_int(label="Red", default_value=red, tag="red_input",
                               callback=update_red_callback, min_value=0, max_value=255, width=250)
            dpg.add_slider_int(label="Green", default_value=green, tag="green_input",
                               callback=update_green_callback, min_value=0, max_value=255, width=250)
            dpg.add_slider_int(label="Blue", default_value=blue, tag="blue_input",
                               callback=update_blue_callback, min_value=0, max_value=255, width=250)

            dpg.add_spacing(count=2)
            dpg.add_text("Color Preview:")

            with dpg.drawlist(width=350, height=100):
                dpg.draw_rectangle((10, 10), (340, 90), fill=(red, green, blue), tag="color_preview")

        # Правая колонка - Текст и размер
        with dpg.child_window(width=380, height=350):
            dpg.add_text("Text & Size", color=(100, 255, 200))
            dpg.add_separator()

            dpg.add_input_float(label="Scale", default_value=size, tag="size_input",
                                callback=update_size_callback, min_value=0.1, max_value=10.0, width=200)

            dpg.add_spacing(count=2)
            dpg.add_text("Text Content (for Type 1):")
            dpg.add_input_text(tag="text_input", default_value=text_in, multiline=True,
                               callback=update_text_callback, width=350, height=200)
            dpg.add_text("Use \\n for line breaks", color=(150, 150, 150))

    # Нижняя панель - Логи
    with dpg.group(horizontal=True):
        # WebSocket лог
        with dpg.child_window(width=590, height=250):
            dpg.add_text("WebSocket Activity Log", color=(255, 255, 0))
            dpg.add_separator()

            dpg.add_button(label="Clear Log", callback=clear_log_callback, width=150)

            dpg.add_input_text(tag="log_text", multiline=True, readonly=True,
                               width=-1, height=180, default_value="Ready to connect...")

        # UDP лог
        with dpg.child_window(width=590, height=250):
            dpg.add_text("UDP Messages Log", color=(100, 255, 255))
            dpg.add_separator()

            dpg.add_button(label="Clear UDP Log", callback=clear_udp_log_callback, width=150)

            dpg.add_input_text(tag="udp_log_text", multiline=True, readonly=True,
                               width=-1, height=180, default_value="UDP listener not started...")

# Настройка и запуск
dpg.create_viewport(title="WebSocket AR Controller with UDP", width=1420, height=920)
dpg.setup_dearpygui()
dpg.show_viewport()
dpg.set_primary_window("main_window", True)
dpg.start_dearpygui()

# Cleanup
is_connected = False
udp_listening = False
dpg.destroy_context()