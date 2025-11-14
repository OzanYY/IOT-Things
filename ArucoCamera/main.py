import cv2
import numpy as np
import dearpygui.dearpygui as dpg
from threading import Thread
import time
import json
from datetime import datetime
import socket

# UDP настройки
UDP_IP = "127.0.0.1"
UDP_PORT = 8888


def sendCameraData(l0="0", l1="0", l2="0", l3="0", l4="0", l5="0", l6="0"):
    """Отправка данных по UDP"""
    message = f"C:228:0:{l0}:{l1}:{l2}:{l3}:{l4}:{l5}:{l6}#"
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.sendto(bytes(message, "utf-8"), (UDP_IP, UDP_PORT))
        sock.close()
        return True, message
    except Exception as e:
        return False, str(e)


class ArucoScanner:
    def __init__(self):
        self.cap = None
        self.camera_active = False
        self.scanning = False
        self.frame = None
        self.texture_data = None

        # Параметры ArUco
        self.aruco_dict = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_ARUCO_ORIGINAL)
        self.aruco_params = cv2.aruco.DetectorParameters()
        self.aruco_detector = cv2.aruco.ArucoDetector(self.aruco_dict, self.aruco_params)

        # Размеры окна камеры - FullHD 16:9
        self.width = 1280
        self.height = 720

        # Калибровка
        self.calibrated_markers = {}
        self.calibration_mode = False
        self.tolerance_multiplier = 1.5  # Множитель размера маркера для определения области

        # Текущие считанные значения
        self.current_readings = {}

        # Привязка позиций к строкам (l0-l6)
        self.position_assignments = {
            0: [],  # l0
            1: [],  # l1
            2: [],  # l2
            3: [],  # l3
            4: [],  # l4
            5: [],  # l5
            6: []  # l6
        }

        # UDP настройки
        self.udp_enabled = False
        self.udp_send_interval = 0.1  # Интервал отправки в секундах
        self.last_udp_send = 0

    def init_camera(self):
        """Инициализация камеры"""
        if self.cap is None or not self.cap.isOpened():
            self.cap = cv2.VideoCapture(0)
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            return self.cap.isOpened()
        return True

    def release_camera(self):
        """Освобождение камеры"""
        if self.cap is not None:
            self.cap.release()
            self.cap = None

    def get_marker_center(self, corner):
        """Вычисление центра маркера"""
        corner = corner.reshape((4, 2))
        center_x = int(np.mean(corner[:, 0]))
        center_y = int(np.mean(corner[:, 1]))
        return (center_x, center_y)

    def get_marker_size(self, corner):
        """Вычисление размера маркера (средняя длина сторон)"""
        corner = corner.reshape((4, 2))
        side1 = np.linalg.norm(corner[0] - corner[1])
        side2 = np.linalg.norm(corner[1] - corner[2])
        side3 = np.linalg.norm(corner[2] - corner[3])
        side4 = np.linalg.norm(corner[3] - corner[0])
        avg_size = (side1 + side2 + side3 + side4) / 4
        return avg_size

    def find_position_match(self, center):
        """Поиск ближайшей калиброванной позиции"""
        for pos_idx, marker_data in self.calibrated_markers.items():
            calibrated_center = marker_data['center']
            tolerance = marker_data['tolerance']
            distance = np.sqrt(
                (center[0] - calibrated_center[0]) ** 2 +
                (center[1] - calibrated_center[1]) ** 2
            )
            if distance <= tolerance:
                return pos_idx
        return None

    def get_line_values(self, line_index):
        """Получение значений для конкретной строки"""
        assigned_positions = self.position_assignments.get(line_index, [])
        values = []
        for pos_idx in assigned_positions:
            value = self.current_readings.get(pos_idx, 0)
            values.append(value)
        return values

    def get_line_strings(self):
        """Получение строк для каждой линии (без запятых)"""
        line_strings = []
        for i in range(7):
            values = self.get_line_values(i)
            if values:
                # Объединяем значения без запятых
                line_str = ",".join(map(str, values))
            else:
                line_str = "0"
            line_strings.append(line_str)
        return line_strings

    def get_reading_packet(self):
        """Получение пакета данных в формате C:228:0:l0:l1:l2:l3:l4:l5:l6#"""
        if not self.calibrated_markers:
            return "No calibration"

        line_strings = self.get_line_strings()
        packet = f"C:228:0:{line_strings[0]}:{line_strings[1]}:{line_strings[2]}:{line_strings[3]}:{line_strings[4]}:{line_strings[5]}:{line_strings[6]}#"
        return packet

    def send_udp_data(self):
        """Отправка данных по UDP"""
        if not self.udp_enabled or not self.calibrated_markers:
            return

        current_time = time.time()
        if current_time - self.last_udp_send < self.udp_send_interval:
            return

        line_strings = self.get_line_strings()
        success, result = sendCameraData(
            l0=line_strings[0],
            l1=line_strings[1],
            l2=line_strings[2],
            l3=line_strings[3],
            l4=line_strings[4],
            l5=line_strings[5],
            l6=line_strings[6]
        )

        self.last_udp_send = current_time

        if dpg.does_item_exist("udp_status"):
            if success:
                dpg.set_value("udp_status", f"UDP: Sent at {datetime.now().strftime('%H:%M:%S')}")
                dpg.configure_item("udp_status", color=(100, 255, 100))
            else:
                dpg.set_value("udp_status", f"UDP Error: {result}")
                dpg.configure_item("udp_status", color=(255, 100, 100))

    def calibrate_markers(self):
        """Калибровка - сохранение текущих позиций маркеров с учетом их размера"""
        if self.cap is None or not self.cap.isOpened():
            return False, "Camera is not active"

        ret, frame = self.cap.read()
        if not ret:
            return False, "Failed to capture frame"

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        corners, ids, rejected = self.aruco_detector.detectMarkers(gray)

        if ids is None or len(ids) == 0:
            return False, "No markers detected"

        # Очищаем предыдущую калибровку
        self.calibrated_markers.clear()
        self.current_readings.clear()

        # Сохраняем позиции всех найденных маркеров с их размерами
        for i, corner in enumerate(corners):
            marker_id = ids[i][0]
            center = self.get_marker_center(corner)
            marker_size = self.get_marker_size(corner)

            # Вычисляем радиус области на основе размера маркера
            tolerance = int(marker_size * self.tolerance_multiplier / 2)

            self.calibrated_markers[i] = {
                'center': center,
                'id': marker_id,
                'expected_id': marker_id,
                'size': marker_size,
                'tolerance': tolerance
            }
            self.current_readings[i] = 0

        return True, f"Calibrated {len(self.calibrated_markers)} marker(s)"

    def reassign_position(self, pos1, pos2):
        """Переназначение/обмен позиций маркеров"""
        pos1_exists = pos1 in self.calibrated_markers
        pos2_exists = pos2 in self.calibrated_markers

        # Если обе позиции не существуют
        if not pos1_exists and not pos2_exists:
            return False, f"Positions {pos1} and {pos2} do not exist"

        # Если только одна позиция не существует
        if not pos1_exists:
            return False, f"Position {pos1} does not exist"
        if not pos2_exists:
            return False, f"Position {pos2} does not exist"

        # Обе позиции существуют - меняем их местами
        # Сохраняем данные обеих позиций
        temp_marker = self.calibrated_markers[pos1].copy()
        temp_reading = self.current_readings.get(pos1, 0)

        # Меняем данные местами
        self.calibrated_markers[pos1] = self.calibrated_markers[pos2].copy()
        self.calibrated_markers[pos2] = temp_marker

        # Меняем текущие показания
        self.current_readings[pos1] = self.current_readings.get(pos2, 0)
        self.current_readings[pos2] = temp_reading

        # Обновляем привязки к линиям
        for line_idx, positions in self.position_assignments.items():
            pos1_in_line = pos1 in positions
            pos2_in_line = pos2 in positions

            if pos1_in_line and pos2_in_line:
                # Обе позиции в одной линии - ничего не делаем, они остаются там же
                pass
            elif pos1_in_line:
                # Только pos1 в этой линии
                positions.remove(pos1)
                positions.append(pos2)
                positions.sort()
            elif pos2_in_line:
                # Только pos2 в этой линии
                positions.remove(pos2)
                positions.append(pos1)
                positions.sort()

        return True, f"Positions {pos1} and {pos2} swapped successfully"

    def process_frame(self):
        """Обработка кадра и поиск ArUco маркеров"""
        if self.cap is None or not self.cap.isOpened():
            return None

        ret, frame = self.cap.read()
        if not ret:
            return None

        # Если сканирование активно, ищем маркеры
        if self.scanning:
            # Сбрасываем текущие показания (все позиции = 0)
            for pos_idx in self.calibrated_markers.keys():
                self.current_readings[pos_idx] = 0

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            corners, ids, rejected = self.aruco_detector.detectMarkers(gray)

            # Отображаем калиброванные позиции
            if self.calibrated_markers:
                for pos_idx, marker_data in self.calibrated_markers.items():
                    center = marker_data['center']
                    expected_id = marker_data['expected_id']
                    tolerance = marker_data['tolerance']

                    # Определяем к какой линии принадлежит позиция
                    line_assignment = None
                    for line_idx, positions in self.position_assignments.items():
                        if pos_idx in positions:
                            line_assignment = line_idx
                            break

                    # Рисуем круг на калиброванной позиции (размер зависит от размера маркера)
                    cv2.circle(frame, center, tolerance, (255, 255, 0), 2)
                    cv2.circle(frame, center, 5, (255, 255, 0), -1)

                    # Подпись позиции
                    if line_assignment is not None:
                        text = f"Pos {pos_idx} (L{line_assignment})"
                    else:
                        text = f"Pos {pos_idx} (unassigned)"

                    cv2.putText(
                        frame,
                        text,
                        (center[0] - 50, center[1] - tolerance - 10),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.5,
                        (255, 255, 0),
                        2
                    )

            # Рисуем найденные маркеры
            if ids is not None and len(ids) > 0:
                for i, corner in enumerate(corners):
                    corner_reshaped = corner.reshape((4, 2))
                    corner_int = corner_reshaped.astype(int)
                    marker_id = ids[i][0]
                    center = self.get_marker_center(corner)

                    # Проверяем, соответствует ли маркер калиброванной позиции
                    pos_match = self.find_position_match(center)

                    if pos_match is not None:
                        # Маркер внутри калиброванной позиции - ЗЕЛЕНЫЙ
                        color = (0, 255, 0)
                        status = "Inside calibrated area"

                        # Записываем считанное значение
                        self.current_readings[pos_match] = marker_id

                    else:
                        # Маркер ЗА ПРЕДЕЛАМИ калиброванных позиций - КРАСНЫЙ
                        color = (0, 0, 255)
                        status = "Outside calibrated area - IGNORED"

                    # Рисуем контур
                    cv2.polylines(frame, [corner_int], True, color, 3)

                    # Добавляем информацию о маркере
                    top_left = corner_int[0]

                    # Основной текст с ID
                    text = f"ID: {marker_id}"
                    font = cv2.FONT_HERSHEY_SIMPLEX
                    font_scale = 0.7
                    thickness = 2

                    # Получаем размер текста для фона
                    (text_width, text_height), baseline = cv2.getTextSize(
                        text, font, font_scale, thickness
                    )

                    # Рисуем фон для текста
                    cv2.rectangle(
                        frame,
                        (top_left[0], top_left[1] - text_height - 10),
                        (top_left[0] + text_width, top_left[1]),
                        color,
                        -1
                    )

                    # Рисуем текст
                    cv2.putText(
                        frame,
                        text,
                        (top_left[0], top_left[1] - 5),
                        font,
                        font_scale,
                        (255, 255, 255),
                        thickness
                    )

                    # Статус под маркером (только для красных маркеров)
                    if pos_match is None:
                        bottom_center = (center[0] - 80, center[1] + 30)
                        cv2.putText(
                            frame,
                            "IGNORED",
                            bottom_center,
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.6,
                            color,
                            2
                        )

            # Обновляем текстовое поле со считанными значениями
            reading_packet = self.get_reading_packet()
            if dpg.does_item_exist("reading_output"):
                dpg.set_value("reading_output", reading_packet)

            # Отправляем данные по UDP если включено
            self.send_udp_data()

        # Конвертируем BGR в RGB для DearPyGui
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        frame = frame.astype(np.float32) / 255.0

        return frame

    def camera_loop(self):
        """Основной цикл обработки камеры"""
        while self.camera_active:
            self.frame = self.process_frame()
            if self.frame is not None:
                self.texture_data = self.frame.flatten()
                # Обновляем текстуру в главном потоке через dpg
                if dpg.does_item_exist("texture"):
                    dpg.set_value("texture", self.texture_data)
            time.sleep(0.03)  # ~30 FPS

    def save_calibration(self, filename="calibration.json"):
        """Сохранение калибровки в файл"""
        if not self.calibrated_markers:
            return False, "No calibration data to save"

        data = {
            'timestamp': datetime.now().isoformat(),
            'tolerance_multiplier': self.tolerance_multiplier,
            'markers': {},
            'position_assignments': self.position_assignments
        }

        for pos_idx, marker_data in self.calibrated_markers.items():
            data['markers'][str(pos_idx)] = {
                'center': marker_data['center'],
                'id': int(marker_data['id']),
                'expected_id': int(marker_data['expected_id']),
                'size': float(marker_data['size']),
                'tolerance': int(marker_data['tolerance'])
            }

        try:
            with open(filename, 'w') as f:
                json.dump(data, f, indent=2)
            return True, f"Calibration saved to {filename}"
        except Exception as e:
            return False, f"Error saving: {str(e)}"

    def load_calibration(self, filename="calibration.json"):
        """Загрузка калибровки из файла"""
        try:
            with open(filename, 'r') as f:
                data = json.load(f)

            self.tolerance_multiplier = data.get('tolerance_multiplier', 1.5)
            self.calibrated_markers.clear()
            self.current_readings.clear()

            for pos_idx, marker_data in data['markers'].items():
                pos_idx_int = int(pos_idx)
                self.calibrated_markers[pos_idx_int] = {
                    'center': tuple(marker_data['center']),
                    'id': marker_data['id'],
                    'expected_id': marker_data['expected_id'],
                    'size': marker_data.get('size', 50),
                    'tolerance': marker_data.get('tolerance', 50)
                }
                self.current_readings[pos_idx_int] = 0

            # Загружаем привязки позиций
            if 'position_assignments' in data:
                self.position_assignments = {int(k): v for k, v in data['position_assignments'].items()}

            return True, f"Loaded {len(self.calibrated_markers)} marker(s)"
        except FileNotFoundError:
            return False, "Calibration file not found"
        except Exception as e:
            return False, f"Error loading: {str(e)}"


scanner = ArucoScanner()


def start_camera():
    """Запуск камеры"""
    if scanner.init_camera():
        scanner.camera_active = True
        camera_thread = Thread(target=scanner.camera_loop, daemon=True)
        camera_thread.start()
        dpg.configure_item("start_btn", enabled=False)
        dpg.configure_item("stop_btn", enabled=True)
        dpg.configure_item("scan_btn", enabled=True)
        dpg.configure_item("calibrate_btn", enabled=True)
        dpg.set_value("status_text", "Status: Camera started")
    else:
        dpg.set_value("status_text", "Status: Failed to open camera")


def stop_camera():
    """Остановка камеры"""
    scanner.camera_active = False
    scanner.scanning = False
    scanner.release_camera()
    dpg.configure_item("start_btn", enabled=True)
    dpg.configure_item("stop_btn", enabled=False)
    dpg.configure_item("scan_btn", enabled=False)
    dpg.configure_item("calibrate_btn", enabled=False)
    dpg.set_value("status_text", "Status: Camera stopped")
    dpg.set_value("scan_btn", label="Start Scanning")


def toggle_scanning():
    """Переключение режима сканирования"""
    scanner.scanning = not scanner.scanning
    if scanner.scanning:
        dpg.set_value("scan_btn", label="Stop Scanning")
        dpg.set_value("status_text", "Status: Scanning for ArUco markers...")
    else:
        dpg.set_value("scan_btn", label="Start Scanning")
        dpg.set_value("status_text", "Status: Scanning stopped")
        dpg.set_value("reading_output", "")
        dpg.set_value("udp_status", "UDP: Idle")
        dpg.configure_item("udp_status", color=(150, 150, 150))


def toggle_udp():
    """Переключение UDP отправки"""
    scanner.udp_enabled = not scanner.udp_enabled
    if scanner.udp_enabled:
        dpg.set_value("udp_btn", label="Stop UDP")
        dpg.set_value("udp_status", "UDP: Enabled")
        dpg.configure_item("udp_status", color=(100, 255, 100))
    else:
        dpg.set_value("udp_btn", label="Start UDP")
        dpg.set_value("udp_status", "UDP: Disabled")
        dpg.configure_item("udp_status", color=(255, 150, 100))


def send_udp_once():
    """Однократная отправка по UDP"""
    if not scanner.calibrated_markers:
        dpg.set_value("status_text", "Status: No calibration data to send")
        return

    line_strings = scanner.get_line_strings()
    success, result = sendCameraData(
        l0=line_strings[0],
        l1=line_strings[1],
        l2=line_strings[2],
        l3=line_strings[3],
        l4=line_strings[4],
        l5=line_strings[5],
        l6=line_strings[6]
    )

    if success:
        dpg.set_value("status_text", f"Status: UDP sent - {result}")
        dpg.set_value("udp_status", f"UDP: Manual send at {datetime.now().strftime('%H:%M:%S')}")
        dpg.configure_item("udp_status", color=(100, 255, 100))
    else:
        dpg.set_value("status_text", f"Status: UDP error - {result}")
        dpg.set_value("udp_status", f"UDP Error: {result}")
        dpg.configure_item("udp_status", color=(255, 100, 100))


def calibrate_markers():
    """Калибровка маркеров"""
    success, message = scanner.calibrate_markers()
    if success:
        dpg.set_value("status_text", f"Status: {message}")
        dpg.set_value("calibration_info", f"Calibrated positions: {len(scanner.calibrated_markers)}")
        update_marker_list()
        update_assignment_ui()
        update_reassignment_ui()
        dpg.set_value("reading_output", "")
    else:
        dpg.set_value("status_text", f"Status: Calibration failed - {message}")


def clear_calibration():
    """Очистка калибровки"""
    scanner.calibrated_markers.clear()
    scanner.current_readings.clear()
    dpg.set_value("status_text", "Status: Calibration cleared")
    dpg.set_value("calibration_info", "Calibrated positions: 0")
    dpg.set_value("reading_output", "")
    update_marker_list()
    update_assignment_ui()
    update_reassignment_ui()


def save_calibration():
    """Сохранение калибровки"""
    success, message = scanner.save_calibration()
    dpg.set_value("status_text", f"Status: {message}")


def load_calibration():
    """Загрузка калибровки"""
    success, message = scanner.load_calibration()
    dpg.set_value("status_text", f"Status: {message}")
    if success:
        dpg.set_value("calibration_info", f"Calibrated positions: {len(scanner.calibrated_markers)}")
        dpg.set_value("reading_output", "")
        update_marker_list()
        update_assignment_ui()
        update_reassignment_ui()


def copy_reading():
    """Копирование считанных значений в буфер обмена"""
    reading = dpg.get_value("reading_output")
    if reading and reading != "No calibration":
        dpg.set_clipboard_text(reading)
        dpg.set_value("status_text", "Status: Reading copied to clipboard")


def update_marker_list():
    """Обновление списка калиброванных маркеров"""
    if dpg.does_item_exist("marker_list_group"):
        dpg.delete_item("marker_list_group", children_only=True)

        if scanner.calibrated_markers:
            sorted_positions = sorted(scanner.calibrated_markers.items())
            for pos_idx, marker_data in sorted_positions:
                center = marker_data['center']
                marker_id = marker_data['expected_id']
                tolerance = marker_data['tolerance']
                size = marker_data.get('size', 0)

                # Определяем принадлежность к линии
                line_assignment = None
                for line_idx, positions in scanner.position_assignments.items():
                    if pos_idx in positions:
                        line_assignment = line_idx
                        break

                if line_assignment is not None:
                    text = f"Position {pos_idx}: ID {marker_id} at ({center[0]}, {center[1]}) size:{int(size)}px radius:{tolerance}px -> L{line_assignment}"
                else:
                    text = f"Position {pos_idx}: ID {marker_id} at ({center[0]}, {center[1]}) size:{int(size)}px radius:{tolerance}px -> Unassigned"

                dpg.add_text(text, parent="marker_list_group", color=(150, 255, 150))
        else:
            dpg.add_text("No calibrated positions", parent="marker_list_group", color=(150, 150, 150))


def update_assignment_ui():
    """Обновление UI привязки позиций"""
    if dpg.does_item_exist("assignment_group"):
        dpg.delete_item("assignment_group", children_only=True)

        if scanner.calibrated_markers:
            num_positions = len(scanner.calibrated_markers)

            for line_idx in range(7):
                with dpg.group(horizontal=True, parent="assignment_group"):
                    dpg.add_text(f"L{line_idx}:", color=(255, 200, 100))

                    # Создаем чекбоксы для каждой позиции
                    for pos_idx in sorted(scanner.calibrated_markers.keys()):
                        is_assigned = pos_idx in scanner.position_assignments[line_idx]
                        dpg.add_checkbox(
                            label=f"Pos{pos_idx}",
                            default_value=is_assigned,
                            callback=lambda s, a, u: toggle_position_assignment(u[0], u[1]),
                            user_data=(line_idx, pos_idx)
                        )
        else:
            dpg.add_text("No calibrated positions to assign", parent="assignment_group", color=(150, 150, 150))


def update_reassignment_ui():
    """Обновление UI переназначения позиций"""
    if dpg.does_item_exist("reassignment_group"):
        dpg.delete_item("reassignment_group", children_only=True)

        if scanner.calibrated_markers:
            dpg.add_text("Swap/Reassign positions:", parent="reassignment_group", color=(200, 200, 200))
            dpg.add_text("If both positions exist, they will be swapped", parent="reassignment_group",
                         color=(150, 150, 150))

            with dpg.group(horizontal=True, parent="reassignment_group"):
                dpg.add_text("Position 1:")
                dpg.add_input_int(
                    tag="reassign_from",
                    default_value=0,
                    width=80,
                    parent="reassignment_group"
                )
                dpg.add_text("Position 2:")
                dpg.add_input_int(
                    tag="reassign_to",
                    default_value=0,
                    width=80,
                    parent="reassignment_group"
                )
                dpg.add_button(
                    label="Swap",
                    callback=do_reassignment,
                    parent="reassignment_group"
                )
        else:
            dpg.add_text("No calibrated positions to reassign", parent="reassignment_group", color=(150, 150, 150))


def do_reassignment():
    """Выполнение переназначения/обмена позиций"""
    pos1 = dpg.get_value("reassign_from")
    pos2 = dpg.get_value("reassign_to")

    if pos1 == pos2:
        dpg.set_value("status_text", "Status: Cannot swap position with itself")
        return

    success, message = scanner.reassign_position(pos1, pos2)
    dpg.set_value("status_text", f"Status: {message}")

    if success:
        update_marker_list()
        update_assignment_ui()
        update_reassignment_ui()


def toggle_position_assignment(line_idx, pos_idx):
    """Переключение привязки позиции к линии"""
    # Сначала удаляем позицию из всех линий
    for line in scanner.position_assignments.values():
        if pos_idx in line:
            line.remove(pos_idx)

    # Получаем текущее состояние чекбокса
    is_checked = dpg.get_value(dpg.last_item())

    # Если чекбокс установлен, добавляем позицию в эту линию
    if is_checked:
        if pos_idx not in scanner.position_assignments[line_idx]:
            scanner.position_assignments[line_idx].append(pos_idx)
            scanner.position_assignments[line_idx].sort()

    update_marker_list()
    dpg.set_value("status_text", f"Status: Position {pos_idx} assignment updated")


def update_udp_settings():
    """Обновление настроек UDP"""
    try:
        new_ip = dpg.get_value("udp_ip_input")
        new_port = int(dpg.get_value("udp_port_input"))

        global UDP_IP, UDP_PORT
        UDP_IP = new_ip
        UDP_PORT = new_port

        dpg.set_value("status_text", f"Status: UDP settings updated - {UDP_IP}:{UDP_PORT}")
    except ValueError:
        dpg.set_value("status_text", "Status: Invalid port number")


def update_tolerance_multiplier():
    """Обновление множителя размера области"""
    try:
        new_multiplier = float(dpg.get_value("tolerance_multiplier_input"))
        if new_multiplier > 0:
            scanner.tolerance_multiplier = new_multiplier
            dpg.set_value("status_text", f"Status: Tolerance multiplier updated to {new_multiplier}")
        else:
            dpg.set_value("status_text", "Status: Multiplier must be positive")
    except ValueError:
        dpg.set_value("status_text", "Status: Invalid multiplier value")


def on_close():
    """Обработчик закрытия приложения"""
    scanner.camera_active = False
    scanner.release_camera()
    dpg.stop_dearpygui()


# Создание GUI
dpg.create_context()

# Создание текстуры для отображения видео (FullHD 720p - 1280x720)
with dpg.texture_registry(show=False):
    blank_texture = np.zeros((scanner.height, scanner.width, 3), dtype=np.float32)
    dpg.add_raw_texture(
        width=scanner.width,
        height=scanner.height,
        default_value=blank_texture.flatten(),
        format=dpg.mvFormat_Float_rgb,
        tag="texture"
    )

# Главное окно
with dpg.window(label="ArUco Marker Scanner", tag="main_window"):
    # Заголовок
    dpg.add_text("ArUco Marker Detection & Calibration System", color=(100, 200, 255))
    dpg.add_text("Camera: 1280x720 (HD 16:9)", color=(150, 150, 150))
    dpg.add_separator()

    # Панель управления камерой
    with dpg.group(horizontal=True):
        dpg.add_button(
            label="Start Camera",
            callback=start_camera,
            tag="start_btn",
            width=120
        )
        dpg.add_button(
            label="Stop Camera",
            callback=stop_camera,
            tag="stop_btn",
            width=120,
            enabled=False
        )
        dpg.add_button(
            label="Start Scanning",
            callback=toggle_scanning,
            tag="scan_btn",
            width=120,
            enabled=False
        )

    dpg.add_separator()

    # Панель калибровки
    dpg.add_text("Calibration Controls:", color=(255, 200, 100))
    with dpg.group(horizontal=True):
        dpg.add_button(
            label="Calibrate",
            callback=calibrate_markers,
            tag="calibrate_btn",
            width=120,
            enabled=False
        )
        dpg.add_button(
            label="Clear Calibration",
            callback=clear_calibration,
            width=120
        )
        dpg.add_button(
            label="Save",
            callback=save_calibration,
            width=80
        )
        dpg.add_button(
            label="Load",
            callback=load_calibration,
            width=80
        )

    # Настройка множителя размера области
    with dpg.group(horizontal=True):
        dpg.add_text("Area size multiplier:")
        dpg.add_input_float(
            tag="tolerance_multiplier_input",
            default_value=scanner.tolerance_multiplier,
            width=80,
            step=0.1
        )
        dpg.add_button(
            label="Update",
            callback=update_tolerance_multiplier,
            width=80
        )
        dpg.add_text("(affects next calibration)", color=(150, 150, 150))

    dpg.add_text("Calibrated positions: 0", tag="calibration_info", color=(150, 255, 150))

    dpg.add_separator()

    # UDP настройки
    dpg.add_text("UDP Settings:", color=(100, 255, 255))
    with dpg.group(horizontal=True):
        dpg.add_text("IP:")
        dpg.add_input_text(
            tag="udp_ip_input",
            default_value=UDP_IP,
            width=120
        )
        dpg.add_text("Port:")
        dpg.add_input_text(
            tag="udp_port_input",
            default_value=str(UDP_PORT),
            width=80
        )
        dpg.add_button(
            label="Update",
            callback=update_udp_settings,
            width=80
        )

    with dpg.group(horizontal=True):
        dpg.add_button(
            label="Start UDP",
            callback=toggle_udp,
            tag="udp_btn",
            width=120
        )
        dpg.add_button(
            label="Send Once",
            callback=send_udp_once,
            width=120
        )

    dpg.add_text("UDP: Disabled", tag="udp_status", color=(255, 150, 100))

    dpg.add_separator()

    # Вывод считанных значений
    dpg.add_text("Reading Output (Packet):", color=(100, 255, 200))
    with dpg.group(horizontal=True):
        dpg.add_input_text(
            tag="reading_output",
            default_value="",
            width=800,
            readonly=True
        )
        dpg.add_button(
            label="Copy",
            callback=copy_reading,
            width=80
        )
    dpg.add_text("Format: C:228:0:l0:l1:l2:l3:l4:l5:l6#",
                 color=(150, 150, 150))

    dpg.add_separator()

    # Статус
    dpg.add_text("Status: Ready", tag="status_text", color=(200, 200, 200))

    dpg.add_separator()

    # Окно с видео
    dpg.add_text("Camera View (1280x720):", color=(150, 150, 150))
    dpg.add_image("texture")

    dpg.add_separator()

    # Переназначение позиций
    with dpg.collapsing_header(label="Position Swap/Reassignment", default_open=True):
        dpg.add_text("Swap two calibrated positions:", color=(200, 200, 200))
        with dpg.group(tag="reassignment_group"):
            dpg.add_text("No calibrated positions to reassign", color=(150, 150, 150))

    dpg.add_separator()

    # Привязка позиций к линиям
    with dpg.collapsing_header(label="Position Assignment (L0-L6)", default_open=True):
        dpg.add_text("Assign calibrated positions to lines:", color=(200, 200, 200))
        with dpg.group(tag="assignment_group"):
            dpg.add_text("No calibrated positions to assign", color=(150, 150, 150))

    dpg.add_separator()

    # Список калиброванных маркеров
    with dpg.collapsing_header(label="Calibrated Markers", default_open=True):
        with dpg.group(tag="marker_list_group"):
            dpg.add_text("No calibrated positions", color=(150, 150, 150))

    # Информация
    with dpg.collapsing_header(label="Information", default_open=False):
        dpg.add_text("Camera Controls:", color=(200, 200, 100))
        dpg.add_text("• Click 'Start Camera' to activate the webcam")
        dpg.add_text("• Click 'Start Scanning' to begin ArUco detection")
        dpg.add_text("• Camera resolution: 1280x720 (HD 16:9)")
        dpg.add_text("")
        dpg.add_text("UDP Controls:", color=(200, 200, 100))
        dpg.add_text("• Configure IP and Port, then click 'Update'")
        dpg.add_text("• 'Start UDP' - enables automatic sending during scanning")
        dpg.add_text("• 'Send Once' - manually send current data")
        dpg.add_text("• Data is sent automatically every 100ms when enabled")
        dpg.add_text("• Format: C:228:0:l0:l1:l2:l3:l4:l5:l6#")
        dpg.add_text("")
        dpg.add_text("Calibration:", color=(200, 200, 100))
        dpg.add_text("• Click 'Calibrate' to save current marker positions")
        dpg.add_text("• Yellow circles show calibrated positions")
        dpg.add_text("• Area size is based on marker size × multiplier")
        dpg.add_text("• Smaller markers = smaller detection areas")
        dpg.add_text("• Larger markers = larger detection areas")
        dpg.add_text("")
        dpg.add_text("Position Swap/Reassignment:", color=(200, 200, 100))
        dpg.add_text("• Enter two position numbers in 'Position 1' and 'Position 2'")
        dpg.add_text("• Click 'Swap' to exchange their data")
        dpg.add_text("• Example: Pos 3 and Pos 5 will swap all their data")
        dpg.add_text("• Includes: marker data, readings, and line assignments")
        dpg.add_text("• Both positions must exist to perform swap")
        dpg.add_text("")
        dpg.add_text("Position Assignment:", color=(200, 200, 100))
        dpg.add_text("• Use checkboxes to assign positions to lines L0-L6")
        dpg.add_text("• Each position can only belong to one line")
        dpg.add_text("• Positions on camera show their line assignment (L0-L6)")
        dpg.add_text("")
        dpg.add_text("Color Coding:", color=(200, 200, 100))
        dpg.add_text("• 🟢 GREEN = Marker inside calibrated area (counted)")
        dpg.add_text("• 🔴 RED = Marker outside calibrated area (IGNORED)")
        dpg.add_text("")
        dpg.add_text("Reading Output:", color=(200, 200, 100))
        dpg.add_text("• Packet format: C:228:0:l0:l1:l2:l3:l4:l5:l6#")
        dpg.add_text("• Each line (l0-l6) contains marker IDs WITHOUT commas")
        dpg.add_text("• Example: C:228:0:12:0:3:0:0:0:45# (IDs 1,2 and 4,5)")
        dpg.add_text("• Click 'Copy' to copy packet to clipboard")

# Настройка DearPyGui - увеличиваем размер окна под FullHD камеру
dpg.create_viewport(
    title="ArUco Scanner with UDP - FullHD",
    width=1320,
    height=1400,
    resizable=True
)

dpg.setup_dearpygui()
dpg.show_viewport()
dpg.set_primary_window("main_window", True)

# Обработчик закрытия
dpg.set_exit_callback(on_close)

# Главный цикл
dpg.start_dearpygui()
dpg.destroy_context()