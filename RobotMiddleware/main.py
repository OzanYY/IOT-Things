import asyncio
import socket
import datetime
import dearpygui.dearpygui as dpg
import threading
import json
import os
from typing import Dict, List, Optional

# Global variables
_robots: Dict[str, 'RobotController'] = {}  # Dictionary to store robot instances
_running_robots: Dict[str, bool] = {}  # Track which robots are running
_selected_robot_for_positions: Optional[str] = None  # Currently selected robot for position editing

CONFIG_FILE = "udp_interceptor_config.json"


class RobotController:
    def __init__(self, robot_id, name, listen_ip, listen_port, target_ip, target_port, height_map, positions=None,
                 delay=2.0):
        self.robot_id = robot_id
        self.name = name
        self.listen_ip = listen_ip
        self.listen_port = listen_port
        self.target_ip = target_ip
        self.target_port = target_port
        self.height_map = height_map.copy()
        self.delay = delay
        self.running = False
        self.lock = False
        self.loop = None
        self.task = None
        self.thread = None

        # Robot-specific positions
        self.positions = positions if positions is not None else {
            "1": {"X": -130, "Y": -180, "name": "park"},
            "2": {"X": 200, "Y": -180, "name": "middle"},
            "3": {"X": 200, "Y": 0, "name": "start"},
            "4": {"X": 295, "Y": -60, "name": "main 1"},
            "5": {"X": 200, "Y": -57, "name": "main 2"},
            "6": {"X": 295, "Y": -6, "name": "main 3"},
            "7": {"X": 200, "Y": 0, "name": "main 4"},
            "8": {"X": 295, "Y": 47, "name": "main 5"},
            "9": {"X": 200, "Y": 47, "name": "main 6"},
            "10": {"X": 100, "Y": -200, "name": "shop 1"},
            "11": {"X": 165, "Y": -147, "name": "shop 2"},
            "12": {"X": 165, "Y": 147, "name": "shop 3"},
            "13": {"X": 100, "Y": 200, "name": "shop 4"}
        }

        # Statistics
        self.stats = {
            "packets_received": 0,
            "packets_sent": 0,
            "last_packet": "",
            "errors": 0
        }

    def generate_queue(self, pos1, pos2):
        """Generate movement queue for robot"""
        g_up = self.height_map.get("G_up", 420)
        g_down = self.height_map.get("G_down", 327)
        g_move = self.height_map.get("G_move", g_up)

        queue = [
            self.create_packet(pos1["X"], pos1["Y"], g_move, 0),
            self.create_packet(pos1["X"], pos1["Y"], g_up, 1),
            self.create_packet(pos1["X"], pos1["Y"], g_down, 1),
            self.create_packet(pos1["X"], pos1["Y"], g_up, 1),
            self.create_packet(pos2["X"], pos2["Y"], g_move, 1),
            self.create_packet(pos2["X"], pos2["Y"], g_down, 1),
            self.create_packet(pos2["X"], pos2["Y"], g_down, 0),
            self.create_packet(pos2["X"], pos2["Y"], g_up, 0),
            self.create_packet(self.positions["3"]["X"], self.positions["3"]["Y"], g_move, 0)
        ]
        return queue

    def create_packet(self, x, y, g, v):
        """Create packet string"""
        return f"p:{x}:{y}:{g}:{v}#"

    def parse_packet(self, packet):
        """Parse incoming packet"""
        try:
            data = packet.strip('p:').strip('#')
            parts = data.split(':')
            x = str(int(float(parts[0])))
            y = str(int(float(parts[1])))
            g = str(int(float(parts[2])))
            v = str(int(float(parts[3])))
            return x, y, g, v
        except Exception as e:
            log_message(f"[{self.name}] Packet parse error: {str(e)}", "ERROR")
            self.stats["errors"] += 1
            return None, None, None, None

    async def send_udp_message(self, message):
        """Send UDP message with robot logic"""
        if self.lock:
            log_message(f"[{self.name}] Busy, skipping packet", "WARNING")
            return

        self.lock = True

        try:
            x, y, g, v = self.parse_packet(message)

            if x is None or x not in self.positions or y not in self.positions:
                log_message(f"[{self.name}] Invalid position IDs: {x}, {y}", "ERROR")
                self.lock = False
                return

            pos1 = self.positions[x]
            pos2 = self.positions[y]

            queue = self.generate_queue(pos1, pos2)

            log_message(
                f"[{self.name}] Processing movement: {x}({pos1.get('name', '')}) -> {y}({pos2.get('name', '')})",
                "INFO")

            for idx, command in enumerate(queue):
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.sendto(bytes(command, "utf-8"), (self.target_ip, self.target_port))
                log_message(f"[{self.name}] Sent [{idx + 1}/{len(queue)}]: {command}", "SUCCESS")
                self.stats["packets_sent"] += 1
                update_robot_stats(self.robot_id)
                sock.close()
                await asyncio.sleep(self.delay)
        except Exception as e:
            log_message(f"[{self.name}] Send error: {str(e)}", "ERROR")
            self.stats["errors"] += 1
            update_robot_stats(self.robot_id)
        finally:
            self.lock = False

    async def receive_udp_message(self):
        """Receive UDP messages"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.listen_ip, self.listen_port))
        except OSError as e:
            log_message(f"[{self.name}] Failed to bind {self.listen_ip}:{self.listen_port} - {str(e)}", "ERROR")
            return

        sock.setblocking(False)

        log_message(f"[{self.name}] Listening on {self.listen_ip}:{self.listen_port}", "SUCCESS")

        while self.running:
            try:
                data, addr = sock.recvfrom(1024)
                message = data.decode()
                self.stats["packets_received"] += 1
                self.stats["last_packet"] = message
                log_message(f"[{self.name}] Received from {addr}: {message}", "INFO")
                update_robot_stats(self.robot_id)

                asyncio.create_task(self.send_udp_message(message))
            except BlockingIOError:
                await asyncio.sleep(0.1)
            except Exception as e:
                log_message(f"[{self.name}] Receive error: {str(e)}", "ERROR")
                self.stats["errors"] += 1
                update_robot_stats(self.robot_id)

        sock.close()
        log_message(f"[{self.name}] Stopped listening", "WARNING")

    def run_async_loop(self):
        """Run asyncio loop in separate thread"""
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        self.task = self.loop.create_task(self.receive_udp_message())
        self.loop.run_until_complete(self.task)

    def start(self):
        """Start robot controller"""
        if self.running:
            log_message(f"[{self.name}] Already running!", "WARNING")
            return

        self.running = True
        self.stats["packets_received"] = 0
        self.stats["packets_sent"] = 0
        self.stats["errors"] = 0

        self.thread = threading.Thread(target=self.run_async_loop, daemon=True)
        self.thread.start()

        log_message(f"[{self.name}] Started", "SUCCESS")

    def stop(self):
        """Stop robot controller"""
        if not self.running:
            log_message(f"[{self.name}] Not running!", "WARNING")
            return

        self.running = False

        if self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)

        log_message(f"[{self.name}] Stopped", "WARNING")

    def add_position(self, pos_id: str, x: int, y: int, name: str = ""):
        """Add or update position for this robot"""
        self.positions[pos_id] = {"X": x, "Y": y, "name": name}

    def delete_position(self, pos_id: str):
        """Delete position for this robot"""
        if pos_id in self.positions:
            del self.positions[pos_id]

    def get_position(self, pos_id: str) -> Optional[dict]:
        """Get position by ID"""
        return self.positions.get(pos_id)

    def to_dict(self) -> dict:
        """Convert robot to dictionary for saving"""
        return {
            "name": self.name,
            "listen_ip": self.listen_ip,
            "listen_port": self.listen_port,
            "target_ip": self.target_ip,
            "target_port": self.target_port,
            "height_map": self.height_map,
            "positions": self.positions,
            "delay": self.delay
        }

    @classmethod
    def from_dict(cls, robot_id: str, data: dict) -> 'RobotController':
        """Create robot from dictionary"""
        return cls(
            robot_id=robot_id,
            name=data["name"],
            listen_ip=data["listen_ip"],
            listen_port=data["listen_port"],
            target_ip=data["target_ip"],
            target_port=data["target_port"],
            height_map=data["height_map"],
            positions=data.get("positions", None),
            delay=data.get("delay", 2.0)
        )


def log_message(message: str, level: str = "INFO"):
    """Add log message to the console"""
    timestamp = datetime.datetime.now().strftime("%H:%M:%S")
    color_map = {
        "INFO": (255, 255, 255),
        "SUCCESS": (0, 255, 0),
        "WARNING": (255, 255, 0),
        "ERROR": (255, 0, 0)
    }

    if dpg.does_item_exist("log_window"):
        try:
            with dpg.mutex():
                dpg.add_text(f"[{timestamp}] [{level}] {message}",
                             parent="log_window",
                             color=color_map.get(level, (255, 255, 255)))

            # Auto-scroll to bottom
            dpg.set_y_scroll("log_window", dpg.get_y_scroll_max("log_window"))
        except:
            pass


def save_config():
    """Save configuration to file"""
    config = {
        "robots": {robot_id: robot.to_dict() for robot_id, robot in _robots.items()}
    }

    try:
        with open(CONFIG_FILE, 'w') as f:
            json.dump(config, f, indent=4)
        log_message("Configuration saved successfully", "SUCCESS")
    except Exception as e:
        log_message(f"Failed to save config: {str(e)}", "ERROR")


def load_config():
    """Load configuration from file"""
    global _robots, _selected_robot_for_positions

    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r') as f:
                config = json.load(f)

            # Load robots
            robots_data = config.get("robots", {})
            for robot_id, robot_data in robots_data.items():
                robot = RobotController.from_dict(robot_id, robot_data)
                _robots[robot_id] = robot

            refresh_robots_list()
            refresh_robot_selector()
            log_message("Configuration loaded successfully", "SUCCESS")

            # Select first robot for positions if available
            if _robots and _selected_robot_for_positions is None:
                first_robot_id = list(_robots.keys())[0]
                select_robot_for_positions(first_robot_id)
        except Exception as e:
            log_message(f"Failed to load config: {str(e)}", "ERROR")


def select_robot_for_positions(robot_id: str):
    """Select robot for position management"""
    global _selected_robot_for_positions

    if robot_id not in _robots:
        log_message(f"Robot {robot_id} not found", "ERROR")
        return

    _selected_robot_for_positions = robot_id

    # Update UI
    robot = _robots[robot_id]
    if dpg.does_item_exist("selected_robot_text"):
        dpg.set_value("selected_robot_text", f"Selected Robot: {robot.name} ({robot_id})")
        dpg.configure_item("selected_robot_text", color=(100, 200, 255))

    # Refresh positions table
    refresh_positions_table()
    log_message(f"Selected robot '{robot.name}' for position management", "INFO")


def refresh_positions_table():
    """Refresh positions table display for selected robot"""
    global _selected_robot_for_positions

    if not dpg.does_item_exist("positions_table"):
        return

    # Delete all rows except header
    children = dpg.get_item_children("positions_table", slot=1)  # slot 1 is rows
    if children:
        for child in children:
            dpg.delete_item(child)

    if _selected_robot_for_positions is None or _selected_robot_for_positions not in _robots:
        with dpg.table_row(parent="positions_table"):
            dpg.add_text("No robot selected", color=(150, 150, 150))
            dpg.add_text("")
            dpg.add_text("")
            dpg.add_text("")
            dpg.add_text("")
        return

    robot = _robots[_selected_robot_for_positions]

    if not robot.positions:
        with dpg.table_row(parent="positions_table"):
            dpg.add_text("No positions", color=(150, 150, 150))
            dpg.add_text("")
            dpg.add_text("")
            dpg.add_text("")
            dpg.add_text("")
        return

    # Add data rows
    for pos_id, coords in sorted(robot.positions.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 999):
        with dpg.table_row(parent="positions_table"):
            dpg.add_text(pos_id)
            dpg.add_text(coords.get("name", ""))
            dpg.add_text(str(coords["X"]))
            dpg.add_text(str(coords["Y"]))
            with dpg.group(horizontal=True):
                dpg.add_button(
                    label="Edit",
                    callback=lambda s, a, u: edit_position(u),
                    user_data=pos_id,
                    width=50
                )
                dpg.add_button(
                    label="Del",
                    callback=lambda s, a, u: delete_position(u),
                    user_data=pos_id,
                    width=50
                )


def add_position():
    """Add new position to selected robot"""
    global _selected_robot_for_positions

    if _selected_robot_for_positions is None or _selected_robot_for_positions not in _robots:
        log_message("Please select a robot first", "ERROR")
        return

    pos_id = dpg.get_value("input_pos_id")
    pos_name = dpg.get_value("input_pos_name")
    pos_x = dpg.get_value("input_pos_x")
    pos_y = dpg.get_value("input_pos_y")

    if not pos_id:
        log_message("Position ID cannot be empty", "ERROR")
        return

    robot = _robots[_selected_robot_for_positions]

    if pos_id in robot.positions:
        log_message(f"Position {pos_id} already exists. Updating...", "WARNING")

    robot.add_position(pos_id, pos_x, pos_y, pos_name)
    refresh_positions_table()
    log_message(f"[{robot.name}] Position {pos_id} '{pos_name}' added/updated: X={pos_x}, Y={pos_y}", "SUCCESS")

    # Clear inputs
    dpg.set_value("input_pos_id", "")
    dpg.set_value("input_pos_name", "")
    dpg.set_value("input_pos_x", 0)
    dpg.set_value("input_pos_y", 0)


def edit_position(pos_id: str):
    """Load position for editing"""
    global _selected_robot_for_positions

    if _selected_robot_for_positions is None or _selected_robot_for_positions not in _robots:
        return

    robot = _robots[_selected_robot_for_positions]
    position = robot.get_position(pos_id)

    if position:
        dpg.set_value("input_pos_id", pos_id)
        dpg.set_value("input_pos_name", position.get("name", ""))
        dpg.set_value("input_pos_x", position["X"])
        dpg.set_value("input_pos_y", position["Y"])
        log_message(f"Position {pos_id} loaded for editing", "INFO")


def delete_position(pos_id: str):
    """Delete position from selected robot"""
    global _selected_robot_for_positions

    if _selected_robot_for_positions is None or _selected_robot_for_positions not in _robots:
        return

    robot = _robots[_selected_robot_for_positions]
    robot.delete_position(pos_id)
    refresh_positions_table()
    log_message(f"[{robot.name}] Position {pos_id} deleted", "SUCCESS")


def copy_positions_to_robot():
    """Copy positions from selected robot to another robot"""
    global _selected_robot_for_positions

    if _selected_robot_for_positions is None or _selected_robot_for_positions not in _robots:
        log_message("Please select a source robot first", "ERROR")
        return

    target_robot_id = dpg.get_value("copy_target_robot")

    if not target_robot_id or target_robot_id not in _robots:
        log_message("Please select a valid target robot", "ERROR")
        return

    if target_robot_id == _selected_robot_for_positions:
        log_message("Source and target robots cannot be the same", "ERROR")
        return

    source_robot = _robots[_selected_robot_for_positions]
    target_robot = _robots[target_robot_id]

    # Copy positions
    target_robot.positions = {}
    for pos_id, pos_data in source_robot.positions.items():
        target_robot.positions[pos_id] = pos_data.copy()

    log_message(f"Positions copied from '{source_robot.name}' to '{target_robot.name}'", "SUCCESS")


def add_robot():
    """Add new robot"""
    robot_id = dpg.get_value("input_robot_id")
    robot_name = dpg.get_value("input_robot_name")
    listen_ip = dpg.get_value("input_robot_listen_ip")
    listen_port = dpg.get_value("input_robot_listen_port")
    target_ip = dpg.get_value("input_robot_target_ip")
    target_port = dpg.get_value("input_robot_target_port")
    g_move = dpg.get_value("input_robot_g_move")
    g_up = dpg.get_value("input_robot_g_up")
    g_down = dpg.get_value("input_robot_g_down")
    delay = dpg.get_value("input_robot_delay")

    if not robot_id or not robot_name:
        log_message("Robot ID and Name cannot be empty", "ERROR")
        return

    if robot_id in _robots:
        log_message(f"Robot {robot_id} already exists. Updating...", "WARNING")
        # Stop if running
        if _robots[robot_id].running:
            _robots[robot_id].stop()

    height_map = {
        "G_move": g_move,
        "G_up": g_up,
        "G_down": g_down
    }

    # Keep existing positions if updating
    existing_positions = None
    if robot_id in _robots:
        existing_positions = _robots[robot_id].positions

    robot = RobotController(
        robot_id=robot_id,
        name=robot_name,
        listen_ip=listen_ip,
        listen_port=listen_port,
        target_ip=target_ip,
        target_port=target_port,
        height_map=height_map,
        positions=existing_positions,
        delay=delay
    )

    _robots[robot_id] = robot
    refresh_robots_list()
    refresh_robot_selector()
    log_message(f"Robot {robot_name} added/updated", "SUCCESS")

    # Auto-select this robot for position management if it's the first one
    global _selected_robot_for_positions
    if len(_robots) == 1 or _selected_robot_for_positions is None:
        select_robot_for_positions(robot_id)

    # Clear inputs
    dpg.set_value("input_robot_id", "")
    dpg.set_value("input_robot_name", "")


def delete_robot(robot_id: str):
    """Delete robot"""
    global _selected_robot_for_positions

    if robot_id in _robots:
        if _robots[robot_id].running:
            _robots[robot_id].stop()
        del _robots[robot_id]

        # Update selected robot if needed
        if _selected_robot_for_positions == robot_id:
            if _robots:
                select_robot_for_positions(list(_robots.keys())[0])
            else:
                _selected_robot_for_positions = None
                if dpg.does_item_exist("selected_robot_text"):
                    dpg.set_value("selected_robot_text", "No robot selected")
                    dpg.configure_item("selected_robot_text", color=(150, 150, 150))
                refresh_positions_table()

        refresh_robots_list()
        refresh_robot_selector()
        log_message(f"Robot {robot_id} deleted", "SUCCESS")


def start_robot(robot_id: str):
    """Start specific robot"""
    if robot_id in _robots:
        _robots[robot_id].start()
        refresh_robots_list()


def stop_robot(robot_id: str):
    """Stop specific robot"""
    if robot_id in _robots:
        _robots[robot_id].stop()
        refresh_robots_list()


def start_all_robots():
    """Start all robots"""
    for robot_id in _robots:
        if not _robots[robot_id].running:
            _robots[robot_id].start()
    refresh_robots_list()
    log_message("All robots started", "SUCCESS")


def stop_all_robots():
    """Stop all robots"""
    for robot_id in _robots:
        if _robots[robot_id].running:
            _robots[robot_id].stop()
    refresh_robots_list()
    log_message("All robots stopped", "WARNING")


def edit_robot(robot_id: str):
    """Load robot data for editing"""
    if robot_id in _robots:
        robot = _robots[robot_id]
        dpg.set_value("input_robot_id", robot_id)
        dpg.set_value("input_robot_name", robot.name)
        dpg.set_value("input_robot_listen_ip", robot.listen_ip)
        dpg.set_value("input_robot_listen_port", robot.listen_port)
        dpg.set_value("input_robot_target_ip", robot.target_ip)
        dpg.set_value("input_robot_target_port", robot.target_port)
        dpg.set_value("input_robot_g_move", robot.height_map.get("G_move", 420))
        dpg.set_value("input_robot_g_up", robot.height_map.get("G_up", 420))
        dpg.set_value("input_robot_g_down", robot.height_map.get("G_down", 327))
        dpg.set_value("input_robot_delay", robot.delay)
        log_message(f"Robot {robot.name} loaded for editing", "INFO")


def update_robot_stats(robot_id: str):
    """Update statistics display for specific robot"""
    if robot_id in _robots:
        robot = _robots[robot_id]
        tag_prefix = f"robot_{robot_id}"

        if dpg.does_item_exist(f"{tag_prefix}_stat_received"):
            dpg.set_value(f"{tag_prefix}_stat_received", f"Received: {robot.stats['packets_received']}")
            dpg.set_value(f"{tag_prefix}_stat_sent", f"Sent: {robot.stats['packets_sent']}")
            dpg.set_value(f"{tag_prefix}_stat_errors", f"Errors: {robot.stats['errors']}")


def refresh_robot_selector():
    """Refresh robot selector combo"""
    if dpg.does_item_exist("robot_selector"):
        robot_items = [f"{robot.name} ({robot_id})" for robot_id, robot in _robots.items()]
        dpg.configure_item("robot_selector", items=robot_items)

        # Set default value if there are robots
        if robot_items and _selected_robot_for_positions:
            robot = _robots[_selected_robot_for_positions]
            dpg.set_value("robot_selector", f"{robot.name} ({_selected_robot_for_positions})")

    if dpg.does_item_exist("copy_target_robot"):
        robot_ids = list(_robots.keys())
        dpg.configure_item("copy_target_robot", items=robot_ids)


def on_robot_selected(sender, app_data):
    """Handle robot selection from combo"""
    # Extract robot_id from selection "Name (ID)"
    if app_data and "(" in app_data:
        robot_id = app_data.split("(")[-1].strip(")")
        select_robot_for_positions(robot_id)


def refresh_robots_list():
    """Refresh robots list display"""
    if dpg.does_item_exist("robots_list"):
        dpg.delete_item("robots_list", children_only=True)

        if not _robots:
            dpg.add_text("No robots added yet", parent="robots_list", color=(150, 150, 150))
            return

        for robot_id, robot in _robots.items():
            with dpg.group(parent="robots_list", horizontal=False):
                # Robot header
                with dpg.group(horizontal=True):
                    status_color = (0, 255, 0) if robot.running else (255, 0, 0)
                    status_text = "RUNNING" if robot.running else "STOPPED"
                    dpg.add_text(f"● {robot.name}", color=status_color)
                    dpg.add_text(f"[{status_text}]", color=status_color)

                # Robot info
                with dpg.child_window(height=220, border=True):
                    dpg.add_text(f"ID: {robot_id}")
                    dpg.add_text(f"Listen: {robot.listen_ip}:{robot.listen_port}")
                    dpg.add_text(f"Target: {robot.target_ip}:{robot.target_port}")
                    dpg.add_text(
                        f"Heights - Move: {robot.height_map['G_move']}, Up: {robot.height_map['G_up']}, Down: {robot.height_map['G_down']}")
                    dpg.add_text(f"Delay: {robot.delay}s")
                    dpg.add_text(f"Positions: {len(robot.positions)}", color=(200, 200, 100))

                    dpg.add_separator()

                    # Statistics
                    dpg.add_text(f"Received: {robot.stats['packets_received']}",
                                 tag=f"robot_{robot_id}_stat_received")
                    dpg.add_text(f"Sent: {robot.stats['packets_sent']}",
                                 tag=f"robot_{robot_id}_stat_sent")
                    dpg.add_text(f"Errors: {robot.stats['errors']}",
                                 tag=f"robot_{robot_id}_stat_errors")

                    dpg.add_separator()

                    # Control buttons
                    with dpg.group(horizontal=True):
                        if robot.running:
                            dpg.add_button(
                                label="Stop",
                                callback=lambda s, a, u: stop_robot(u),
                                user_data=robot_id,
                                width=70
                            )
                        else:
                            dpg.add_button(
                                label="Start",
                                callback=lambda s, a, u: start_robot(u),
                                user_data=robot_id,
                                width=70
                            )

                        dpg.add_button(
                            label="Edit",
                            callback=lambda s, a, u: edit_robot(u),
                            user_data=robot_id,
                            width=70
                        )

                        dpg.add_button(
                            label="Positions",
                            callback=lambda s, a, u: select_robot_for_positions(u),
                            user_data=robot_id,
                            width=70
                        )

                        dpg.add_button(
                            label="Delete",
                            callback=lambda s, a, u: delete_robot(u),
                            user_data=robot_id,
                            width=70
                        )

                dpg.add_spacer(height=10)


def clear_logs():
    """Clear log window"""
    if dpg.does_item_exist("log_window"):
        dpg.delete_item("log_window", children_only=True)
        log_message("Logs cleared", "INFO")


def export_robot_positions():
    """Export positions of selected robot to JSON file"""
    global _selected_robot_for_positions

    if _selected_robot_for_positions is None or _selected_robot_for_positions not in _robots:
        log_message("Please select a robot first", "ERROR")
        return

    robot = _robots[_selected_robot_for_positions]

    try:
        filename = f"positions_{robot.name}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        with open(filename, 'w') as f:
            json.dump(robot.positions, f, indent=4)
        log_message(f"Positions for '{robot.name}' exported to {filename}", "SUCCESS")
    except Exception as e:
        log_message(f"Export failed: {str(e)}", "ERROR")


def import_robot_positions():
    """Import positions for selected robot from JSON file"""
    global _selected_robot_for_positions

    if _selected_robot_for_positions is None or _selected_robot_for_positions not in _robots:
        log_message("Please select a robot first", "ERROR")
        return

    robot = _robots[_selected_robot_for_positions]

    try:
        filename = dpg.get_value("input_import_file")
        with open(filename, 'r') as f:
            robot.positions = json.load(f)
        refresh_positions_table()
        log_message(f"Positions imported for '{robot.name}' from {filename}", "SUCCESS")
    except Exception as e:
        log_message(f"Import failed: {str(e)}", "ERROR")


# Create GUI
dpg.create_context()

# Main Window
with dpg.window(label="UDP Packet Interceptor & Modifier - Multi Robot", tag="main_window"):
    # Control bar
    with dpg.group(horizontal=True):
        dpg.add_button(label="Start All Robots", callback=start_all_robots, width=150, height=35)
        dpg.add_button(label="Stop All Robots", callback=stop_all_robots, width=150, height=35)
        dpg.add_spacer(width=20)
        dpg.add_button(label="Save Config", callback=save_config, width=120)
        dpg.add_button(label="Load Config", callback=load_config, width=120)

    dpg.add_separator()

    # Main content with tabs
    with dpg.tab_bar():
        # Robots Tab
        with dpg.tab(label="Robots Management"):
            with dpg.group(horizontal=True):
                # Add Robot Form
                with dpg.child_window(width=450, height=500):
                    dpg.add_text("Add/Edit Robot", color=(100, 200, 255))
                    dpg.add_separator()

                    dpg.add_input_text(label="Robot ID", tag="input_robot_id", width=300)
                    dpg.add_input_text(label="Robot Name", tag="input_robot_name", width=300)

                    dpg.add_separator()
                    dpg.add_text("Network Configuration")

                    dpg.add_input_text(label="Listen IP", tag="input_robot_listen_ip",
                                       default_value="0.0.0.0", width=300)
                    dpg.add_input_int(label="Listen Port", tag="input_robot_listen_port",
                                      default_value=6666, width=300)

                    dpg.add_input_text(label="Target IP", tag="input_robot_target_ip",
                                       default_value="10.148.11.202", width=300)
                    dpg.add_input_int(label="Target Port", tag="input_robot_target_port",
                                      default_value=8888, width=300)

                    dpg.add_separator()
                    dpg.add_text("Height Map Configuration")

                    dpg.add_input_int(label="G_move (Movement)", tag="input_robot_g_move",
                                      default_value=420, width=300)
                    dpg.add_input_int(label="G_up (Up position)", tag="input_robot_g_up",
                                      default_value=420, width=300)
                    dpg.add_input_int(label="G_down (Grip position)", tag="input_robot_g_down",
                                      default_value=327, width=300)

                    dpg.add_separator()

                    dpg.add_slider_float(label="Command Delay (s)", tag="input_robot_delay",
                                         default_value=2.0, min_value=0.1, max_value=10.0, width=300)

                    dpg.add_spacer(height=10)
                    dpg.add_button(label="Add/Update Robot", callback=add_robot, width=300, height=35)

                dpg.add_spacer(width=20)

                # Robots List
                with dpg.child_window(width=450, height=500):
                    dpg.add_text("Active Robots", color=(100, 200, 255))
                    dpg.add_separator()

                    with dpg.child_window(tag="robots_list", border=False):
                        dpg.add_text("No robots added yet", color=(150, 150, 150))

        # Positions Tab
        with dpg.tab(label="Position Management"):
            # Robot selector
            with dpg.group(horizontal=True):
                dpg.add_text("Select Robot for Positions:")
                dpg.add_combo([], tag="robot_selector", width=300, callback=on_robot_selected)
                dpg.add_text("No robot selected", tag="selected_robot_text", color=(150, 150, 150))

            dpg.add_separator()

            with dpg.group(horizontal=True):
                with dpg.child_window(width=400, height=500):
                    dpg.add_text("Add/Edit Position", color=(100, 200, 255))
                    dpg.add_separator()

                    dpg.add_input_text(label="Position ID", tag="input_pos_id", width=250)
                    dpg.add_input_text(label="Position Name", tag="input_pos_name", width=250)
                    dpg.add_input_int(label="X Coordinate", tag="input_pos_x", default_value=0, width=250)
                    dpg.add_input_int(label="Y Coordinate", tag="input_pos_y", default_value=0, width=250)
                    dpg.add_button(label="Add/Update Position", callback=add_position, width=250, height=30)

                    dpg.add_spacer(height=20)
                    dpg.add_separator()
                    dpg.add_spacer(height=10)

                    dpg.add_text("Import/Export", color=(100, 200, 255))
                    dpg.add_button(label="Export Positions", callback=export_robot_positions, width=250)
                    dpg.add_input_text(label="Import File", tag="input_import_file",
                                       default_value="positions.json", width=250)
                    dpg.add_button(label="Import Positions", callback=import_robot_positions, width=250)

                    dpg.add_spacer(height=20)
                    dpg.add_separator()
                    dpg.add_spacer(height=10)

                    dpg.add_text("Copy Positions", color=(100, 200, 255))
                    dpg.add_combo([], label="Target Robot", tag="copy_target_robot", width=250)
                    dpg.add_button(label="Copy to Selected Robot", callback=copy_positions_to_robot, width=250)

                dpg.add_spacer(width=20)

                with dpg.child_window(width=500, height=500):
                    dpg.add_text("Positions List", color=(100, 200, 255))
                    dpg.add_separator()

                    with dpg.table(tag="positions_table", header_row=True,
                                   borders_innerH=True, borders_outerH=True,
                                   borders_innerV=True, borders_outerV=True,
                                   scrollY=True, height=450):
                        dpg.add_table_column(label="ID", width_fixed=True, init_width_or_weight=50)
                        dpg.add_table_column(label="Name", width_fixed=True, init_width_or_weight=100)
                        dpg.add_table_column(label="X", width_fixed=True, init_width_or_weight=80)
                        dpg.add_table_column(label="Y", width_fixed=True, init_width_or_weight=80)
                        dpg.add_table_column(label="Actions", width_fixed=True, init_width_or_weight=120)

        # Logs Tab
        with dpg.tab(label="Logs"):
            dpg.add_button(label="Clear Logs", callback=clear_logs)
            dpg.add_separator()
            with dpg.child_window(tag="log_window", height=600, border=True,
                                  horizontal_scrollbar=True, autosize_x=False):
                pass

# Setup and show
dpg.create_viewport(title="UDP Interceptor - Multi Robot Controller", width=1000, height=700)
dpg.setup_dearpygui()
dpg.show_viewport()
dpg.set_primary_window("main_window", True)

# Initialize
refresh_robots_list()
refresh_robot_selector()
log_message("Application started", "SUCCESS")
log_message("Add robots to begin interception", "INFO")

# Load config after UI is ready
dpg.set_frame_callback(1, lambda: load_config())

# Start GUI
dpg.start_dearpygui()
dpg.destroy_context()