from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QSpinBox,
                               QPlainTextEdit, QLineEdit, QComboBox, QListWidget, QCheckBox,
                               QProgressBar, QFrame, QSizePolicy, QScrollArea)
from PySide6.QtCore import Qt, QTimer, QObject, QEvent
from sound_manager import SoundManager
from i18n import tx


class _EmptyListHint(QObject):
    """Centered grey text over a QListWidget while it has no rows; text follows the UI language."""

    def __init__(self, list_widget, en, tr):
        super().__init__(list_widget)
        self._list, self._en, self._tr = list_widget, en, tr
        self.label = QLabel(list_widget.viewport())
        self.label.setObjectName("EmptyListHint")
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setWordWrap(True)
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.label.setStyleSheet("color: #64748B; font-size: 13px; background: transparent; border: none;")
        model = list_widget.model()
        for sig in (model.rowsInserted, model.rowsRemoved, model.modelReset):
            sig.connect(lambda *_: self.refresh())
        list_widget.viewport().installEventFilter(self)
        self.refresh()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show):
            self.refresh()
        return False

    def refresh(self):
        from shiboken6 import isValid
        if not (isValid(self.label) and isValid(self._list)):
            return  # model signals can still fire while the list is being torn down
        self.label.setText(tx(self._en, self._tr))
        self.label.setGeometry(self._list.viewport().rect().adjusted(16, 0, -16, 0))
        self.label.setVisible(self._list.count() == 0)


CARD_STYLE = """
    QFrame#%s {
        background-color: #111322;
        border: 1px solid rgba(255, 255, 255, 0.07);
        border-radius: 12px;
    }
"""


def _btn_neutral_qss(accent="#A855F7", height=36, padding="0 14px", font_size=13):
    return f"""
        QPushButton {{
            background-color: #171A2B;
            color: #E2E8F0;
            border: 1px solid rgba(255, 255, 255, 0.10);
            border-radius: 10px;
            padding: {padding};
            min-height: {height - 2}px;
            font-family: 'Segoe UI', sans-serif;
            font-size: {font_size}px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: #1D2136;
            border: 1px solid {accent};
            color: #F1F5F9;
        }}
        QPushButton:pressed {{
            background-color: #131626;
        }}
        QPushButton:disabled {{
            background-color: #111322;
            color: #64748B;
            border: 1px solid rgba(255, 255, 255, 0.05);
        }}
    """


def _btn_cyan_outline_qss(height=36, padding="0 16px", font_size=13):
    return f"""
        QPushButton {{
            background-color: transparent;
            color: #22D3EE;
            border: 1px solid rgba(6, 182, 212, 0.45);
            border-radius: 10px;
            padding: {padding};
            min-height: {height - 2}px;
            font-family: 'Segoe UI', sans-serif;
            font-size: {font_size}px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: rgba(6, 182, 212, 0.12);
            border: 1px solid #22D3EE;
            color: #67E8F9;
        }}
        QPushButton:pressed {{
            background-color: rgba(6, 182, 212, 0.22);
        }}
        QPushButton:disabled {{
            background-color: transparent;
            color: rgba(34, 211, 238, 0.40);
            border: 1px solid rgba(6, 182, 212, 0.20);
        }}
    """


def _btn_danger_hover_qss(height=36, padding="0 14px", font_size=13):
    return f"""
        QPushButton {{
            background-color: #171A2B;
            color: #E2E8F0;
            border: 1px solid rgba(255, 255, 255, 0.10);
            border-radius: 10px;
            padding: {padding};
            min-height: {height - 2}px;
            font-family: 'Segoe UI', sans-serif;
            font-size: {font_size}px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: rgba(239, 68, 68, 0.14);
            color: #FCA5A5;
            border: 1px solid rgba(239, 68, 68, 0.55);
        }}
        QPushButton:pressed {{
            background-color: rgba(239, 68, 68, 0.24);
            border: 1px solid #EF4444;
        }}
        QPushButton:disabled {{
            background-color: #111322;
            color: #64748B;
            border: 1px solid rgba(255, 255, 255, 0.05);
        }}
    """


def _btn_amber_hover_qss(height=36, padding="0 14px", font_size=13):
    return f"""
        QPushButton {{
            background-color: #171A2B;
            color: #E2E8F0;
            border: 1px solid rgba(255, 255, 255, 0.10);
            border-radius: 10px;
            padding: {padding};
            min-height: {height - 2}px;
            font-family: 'Segoe UI', sans-serif;
            font-size: {font_size}px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: rgba(245, 158, 11, 0.14);
            color: #FDE68A;
            border: 1px solid rgba(245, 158, 11, 0.55);
        }}
        QPushButton:pressed {{
            background-color: rgba(245, 158, 11, 0.24);
            border: 1px solid #F59E0B;
        }}
        QPushButton:disabled {{
            background-color: #111322;
            color: #64748B;
            border: 1px solid rgba(255, 255, 255, 0.05);
        }}
    """


def _filter_pill_qss(text_color="#CBD5E1", active_border="#A855F7"):
    return f"""
        QPushButton {{
            background-color: #0D0E18;
            color: #64748B;
            border: 1px solid rgba(255, 255, 255, 0.06);
            border-radius: 8px;
            padding: 0 11px;
            min-height: 26px;
            font-family: 'Segoe UI', sans-serif;
            font-size: 12px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: #171A2B;
            color: {text_color};
            border: 1px solid rgba(255, 255, 255, 0.16);
        }}
        QPushButton:checked {{
            background-color: #171A2B;
            color: {text_color};
            border: 1px solid {active_border};
        }}
    """


def _input_qss(accent="#A855F7", mono=False, height=36):
    family = "Consolas, monospace" if mono else "'Segoe UI', sans-serif"
    size = 12 if mono else 13
    return f"""
        QLineEdit, QSpinBox, QComboBox {{
            background-color: #0D0E18;
            color: #F1F5F9;
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 8px;
            padding: 0 12px;
            min-height: {height - 2}px;
            font-family: {family};
            font-size: {size}px;
        }}
        QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QComboBox:hover {{
            border: 1px solid {accent};
        }}
        QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{
            color: #64748B;
            background-color: #0A0B12;
        }}
        QComboBox::drop-down {{
            border: none;
            width: 24px;
        }}
        QComboBox QAbstractItemView {{
            background-color: #111322;
            color: #F1F5F9;
            border: 1px solid rgba(255, 255, 255, 0.10);
            selection-background-color: #171A2B;
            selection-color: #F1F5F9;
            outline: none;
            padding: 4px;
        }}
        QSpinBox::up-button, QSpinBox::down-button {{
            background: transparent;
            border: none;
            width: 18px;
        }}
    """


def _row_list_qss(mono=False):
    family = "Consolas, monospace" if mono else "'Segoe UI', sans-serif"
    size = 12 if mono else 13
    return f"""
        QListWidget {{
            background-color: #0D0E18;
            color: #CBD5E1;
            border: 1px solid rgba(255, 255, 255, 0.06);
            border-radius: 8px;
            padding: 4px;
            outline: none;
            font-family: {family};
            font-size: {size}px;
        }}
        QListWidget::item {{
            padding: 6px 10px;
            border-bottom: 1px solid rgba(255, 255, 255, 0.05);
            border-radius: 6px;
            color: #CBD5E1;
        }}
        QListWidget::item:hover {{
            background-color: #171A2B;
            color: #F1F5F9;
        }}
        QListWidget::item:selected {{
            background-color: #1E2235;
            color: #F1F5F9;
        }}
    """


def _filter_chk_qss(color="#CBD5E1"):
    return f"""
        QCheckBox {{
            font-family: 'Segoe UI', sans-serif;
            font-size: 12px;
            font-weight: 600;
            color: {color};
            background: transparent;
            spacing: 5px;
            padding: 2px 6px;
        }}
        QCheckBox::indicator {{
            width: 14px;
            height: 14px;
            border-radius: 4px;
            border: 1px solid rgba(255, 255, 255, 0.18);
            background-color: #0D0E18;
        }}
        QCheckBox::indicator:checked {{
            background-color: #171A2B;
            border: 1px solid {color};
        }}
    """


class ServerPagesMixin:
    def _build_control_page(self):
        # 1. Sayfa: Kontrol Paneli (4 Metrik Kartı + Sol Bağlantı & İşlemler + Sağ Çevrimiçi Oyuncular & Mini Konsol)
        page_kontrol = QWidget()
        page_kontrol.setStyleSheet("background: transparent;")
        page_kontrol_layout = QVBoxLayout(page_kontrol)
        page_kontrol_layout.setContentsMargins(0, 0, 0, 0)
        page_kontrol_layout.setSpacing(12)

        # --- Üst Metrik Kartları: DURUM | BELLEK | TPS | OYUNCU ---
        metrics_row = QHBoxLayout()
        metrics_row.setContentsMargins(0, 0, 0, 0)
        metrics_row.setSpacing(12)

        self.summary_cards = []
        self.summary_card_subs = []

        def _make_metric_card(on_click=None, sound_type="teleport"):
            card = QFrame()
            card.setObjectName("ServerMetricCard")
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            card.setMinimumWidth(0)
            if on_click is not None:
                card.setCursor(Qt.PointingHandCursor)
                card.setStyleSheet("""
                    QFrame#ServerMetricCard {
                        background-color: #111322;
                        border: 1px solid rgba(255, 255, 255, 0.07);
                        border-radius: 12px;
                    }
                    QFrame#ServerMetricCard:hover {
                        background-color: #15182B;
                        border: 1px solid rgba(255, 255, 255, 0.14);
                    }
                """)

                def _handle_click(event):
                    if event.button() == Qt.LeftButton:
                        try:
                            if sound_type == "pop":
                                SoundManager.get_instance().play_pop()
                            else:
                                self._shortcut_teleport_nav = True
                                SoundManager.get_instance().play_teleport()
                        except Exception:
                            pass
                        on_click()
                        self._shortcut_teleport_nav = False

                card.mousePressEvent = _handle_click
            else:
                card.setStyleSheet(CARD_STYLE % "ServerMetricCard")
            c_layout = QVBoxLayout(card)
            c_layout.setContentsMargins(16, 14, 16, 14)
            c_layout.setSpacing(5)
            self.summary_cards.append(card)
            return card, c_layout

        hdr_style = (
            "font-family: 'Segoe UI', sans-serif; font-size: 11px; font-weight: 700; "
            "color: #8391A7; letter-spacing: 1px; background: transparent; border: none;"
        )
        sub_style = (
            "font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #94A3B8; "
            "background: transparent; border: none;"
        )

        # Kart 1: DURUM
        card_status, l_status = _make_metric_card()
        self.lbl_card_status_hdr = QLabel("DURUM")
        self.lbl_card_status_hdr.setStyleSheet(hdr_style)
        self.lbl_server_status = QLabel("Kapalı")
        self.lbl_server_status.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 18px; font-weight: 800; "
            "color: #94A3B8; background: transparent; border: none;"
        )
        self.lbl_card_status_sub = QLabel("Sunucu beklemede")
        self.lbl_card_status_sub.setStyleSheet(sub_style)
        l_status.addWidget(self.lbl_card_status_hdr)
        l_status.addWidget(self.lbl_server_status)
        l_status.addWidget(self.lbl_card_status_sub)
        l_status.addStretch()
        metrics_row.addWidget(card_status, 1)

        # Kart 2: BELLEK (Ayrılan RAM + çalışırken canlı RAM & CPU çubukları)
        card_mem, l_mem = _make_metric_card()
        self.lbl_card_mem_hdr = QLabel("BELLEK")
        self.lbl_card_mem_hdr.setStyleSheet(hdr_style)
        self.lbl_ram_alloc = QLabel("4 GB")
        self.lbl_ram_alloc.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 18px; font-weight: 700; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        self.lbl_ram_idle_sub = QLabel("Ayrılan bellek")
        self.lbl_ram_idle_sub.setStyleSheet(sub_style)
        l_mem.addWidget(self.lbl_card_mem_hdr)
        l_mem.addWidget(self.lbl_ram_alloc)
        l_mem.addWidget(self.lbl_ram_idle_sub)

        self._resource_widget = QWidget()
        self._resource_widget.setStyleSheet("background: transparent; border: none;")
        resource_layout = QVBoxLayout(self._resource_widget)
        resource_layout.setContentsMargins(0, 2, 0, 0)
        resource_layout.setSpacing(4)

        self.lbl_ram_usage = QLabel("RAM: 0 MB")
        self.lbl_ram_usage.setStyleSheet(
            "font-family: Consolas, monospace; color: #CBD5E1; font-size: 11px; "
            "background: transparent; border: none;"
        )
        resource_layout.addWidget(self.lbl_ram_usage)

        self.progress_ram = QProgressBar()
        self.progress_ram.setRange(0, 100)
        self.progress_ram.setValue(0)
        self.progress_ram.setTextVisible(False)
        self.progress_ram.setFixedHeight(4)
        self.progress_ram.setStyleSheet(
            "QProgressBar { border: none; border-radius: 2px; background: #171A2B; }"
            "QProgressBar::chunk { background-color: #A855F7; border-radius: 2px; }"
        )
        resource_layout.addWidget(self.progress_ram)

        self.lbl_cpu_usage = QLabel("CPU: 0%")
        self.lbl_cpu_usage.setStyleSheet(
            "font-family: Consolas, monospace; color: #94A3B8; font-size: 11px; "
            "background: transparent; border: none;"
        )
        resource_layout.addWidget(self.lbl_cpu_usage)

        self.progress_cpu = QProgressBar()
        self.progress_cpu.setRange(0, 100)
        self.progress_cpu.setValue(0)
        self.progress_cpu.setTextVisible(False)
        self.progress_cpu.setFixedHeight(4)
        self.progress_cpu.setStyleSheet(
            "QProgressBar { border: none; border-radius: 2px; background: #171A2B; }"
            "QProgressBar::chunk { background-color: #22D3EE; border-radius: 2px; }"
        )
        resource_layout.addWidget(self.progress_cpu)

        self._resource_widget.setVisible(False)
        l_mem.addWidget(self._resource_widget)
        l_mem.addStretch()
        metrics_row.addWidget(card_mem, 1)

        # Resource monitor timer (2s interval)
        self._resource_timer = QTimer(self)
        self._resource_timer.setInterval(2000)
        self._resource_timer.timeout.connect(self._update_resource_usage)

        # Kart 3: TPS (Paper/Purpur/Spigot'ta 30sn sessiz `tps`; Vanilla/Forge/Fabric'te gecikme durumu)
        card_tps, l_tps = _make_metric_card()
        self.lbl_card_tps_hdr = QLabel("TPS")
        self.lbl_card_tps_hdr.setStyleSheet(hdr_style)
        self.lbl_card_tps = QLabel("—")
        self.lbl_card_tps.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 18px; font-weight: 700; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        self.lbl_card_tps_sub = QLabel("Kapalı")
        self.lbl_card_tps_sub.setStyleSheet(sub_style)
        l_tps.addWidget(self.lbl_card_tps_hdr)
        l_tps.addWidget(self.lbl_card_tps)
        l_tps.addWidget(self.lbl_card_tps_sub)
        l_tps.addStretch()
        metrics_row.addWidget(card_tps, 1)

        # Ana thread TPS sorgu zamanlayıcısı (30 sn; sunucu durunca durur)
        self._tps_timer = QTimer(self)
        self._tps_timer.setInterval(30000)
        self._tps_timer.timeout.connect(self._poll_server_tps)

        # Kart 4: OYUNCU
        card_pl, l_pl = _make_metric_card(
            on_click=lambda: self.tab_bar.setCurrentRow(3),
            sound_type="teleport",
        )
        self.lbl_card_pl_hdr = QLabel("OYUNCULAR")
        self.lbl_card_pl_hdr.setStyleSheet(hdr_style)
        self.lbl_card_players = QLabel("0 / 20 Çevrimiçi")
        self.lbl_card_players.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 18px; font-weight: 700; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        self.lbl_card_players_sub = QLabel("Oyunculara git ➔")
        self.lbl_card_players_sub.setStyleSheet(sub_style)
        self.summary_card_subs.append(self.lbl_card_players_sub)
        l_pl.addWidget(self.lbl_card_pl_hdr)
        l_pl.addWidget(self.lbl_card_players)
        l_pl.addWidget(self.lbl_card_players_sub)
        l_pl.addStretch()
        metrics_row.addWidget(card_pl, 1)

        page_kontrol_layout.addLayout(metrics_row)

        # --- Alt 2 Sütun: Sol Bağlantı & İşlemler Kartı + Sağ Çevrimiçi Oyuncular & Mini Konsol ---
        body_row = QHBoxLayout()
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(12)

        # Sol Kart: Bağlantı (Yerel Ağ + Dış Adres UPnP), Yazılım & İçerik, RAM, İşlemler, Katılım Paketi
        kontrol_container = QFrame()
        kontrol_container.setObjectName("ServerControlPanel")
        kontrol_container.setFixedWidth(364)
        kontrol_container.setStyleSheet(CARD_STYLE % "ServerControlPanel")
        outer_kontrol = QVBoxLayout(kontrol_container)
        outer_kontrol.setContentsMargins(0, 0, 0, 0)
        outer_kontrol.setSpacing(0)

        ctrl_scroll = QScrollArea()
        ctrl_scroll.setWidgetResizable(True)
        ctrl_scroll.setFrameShape(QFrame.NoFrame)
        ctrl_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        ctrl_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        ctrl_inner = QWidget()
        ctrl_inner.setStyleSheet("background: transparent;")
        layout_kontrol = QVBoxLayout(ctrl_inner)
        layout_kontrol.setContentsMargins(16, 14, 16, 14)
        layout_kontrol.setSpacing(8)

        self.lbl_conn_title = QLabel("Bağlantı")
        self.lbl_conn_title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 800; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        layout_kontrol.addWidget(self.lbl_conn_title)

        # Yerel ağ IP:port + Kopyala
        self.lbl_card_addr_hdr = QLabel("Yerel ağ")
        self.lbl_card_addr_hdr.setStyleSheet(sub_style)
        layout_kontrol.addWidget(self.lbl_card_addr_hdr)

        addr_row = QHBoxLayout()
        addr_row.setSpacing(8)
        self.lbl_card_address = QLabel("127.0.0.1:25565")
        self.lbl_card_address.setCursor(Qt.PointingHandCursor)
        self.lbl_card_address.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_card_address.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 13px; color: #F1F5F9; "
            "background-color: #0D0E18; border: 1px solid rgba(255, 255, 255, 0.06); "
            "border-radius: 8px; padding: 7px 10px;"
        )

        def _on_addr_click(event):
            if event.button() == Qt.LeftButton:
                try:
                    SoundManager.get_instance().play_pop()
                except Exception:
                    pass
                self.copy_server_address()

        self.lbl_card_address.mousePressEvent = _on_addr_click
        addr_row.addWidget(self.lbl_card_address, 1)

        self.btn_copy_addr = QPushButton("Kopyala")
        self.btn_copy_addr.setCursor(Qt.PointingHandCursor)
        self.btn_copy_addr.setFixedHeight(32)
        self.btn_copy_addr.setStyleSheet(_btn_neutral_qss(height=32, padding="0 12px", font_size=12))
        self.btn_copy_addr.clicked.connect(lambda checked=False: self.copy_server_address())
        self.lbl_card_address_sub = self.btn_copy_addr
        addr_row.addWidget(self.btn_copy_addr)
        layout_kontrol.addLayout(addr_row)

        # Dış adres (UPnP) + Port aç / Kapat
        self.lbl_ext_addr_hdr = QLabel("Dış adres")
        self.lbl_ext_addr_hdr.setStyleSheet(sub_style)
        layout_kontrol.addWidget(self.lbl_ext_addr_hdr)

        ext_row = QHBoxLayout()
        ext_row.setSpacing(6)
        self.lbl_external_address = QLabel("Port yönlendirme kapalı")
        self.lbl_external_address.setCursor(Qt.PointingHandCursor)
        self.lbl_external_address.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_external_address.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 12px; color: #8391A7; "
            "background-color: #0D0E18; border: 1px solid rgba(255, 255, 255, 0.06); "
            "border-radius: 8px; padding: 7px 10px;"
        )

        def _on_ext_addr_click(event):
            if event.button() == Qt.LeftButton and getattr(self, "_active_upnp_mapping", None):
                try:
                    SoundManager.get_instance().play_pop()
                except Exception:
                    pass
                self.copy_external_address()

        self.lbl_external_address.mousePressEvent = _on_ext_addr_click
        ext_row.addWidget(self.lbl_external_address, 1)

        self.btn_copy_ext_addr = QPushButton("Kopyala")
        self.btn_copy_ext_addr.setCursor(Qt.PointingHandCursor)
        self.btn_copy_ext_addr.setFixedHeight(32)
        self.btn_copy_ext_addr.setStyleSheet(_btn_neutral_qss(height=32, padding="0 10px", font_size=12))
        self.btn_copy_ext_addr.clicked.connect(lambda checked=False: self.copy_external_address())
        self.btn_copy_ext_addr.setVisible(False)
        ext_row.addWidget(self.btn_copy_ext_addr)

        self.btn_upnp_toggle = QPushButton("Port aç (UPnP)")
        self.btn_upnp_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_upnp_toggle.setFixedHeight(32)
        self.btn_upnp_toggle.setStyleSheet(_btn_neutral_qss(height=32, padding="0 10px", font_size=12))
        self.btn_upnp_toggle.clicked.connect(lambda checked=False: self.toggle_upnp_port())
        ext_row.addWidget(self.btn_upnp_toggle)
        layout_kontrol.addLayout(ext_row)

        self.lbl_upnp_status = QLabel("")
        self.lbl_upnp_status.setWordWrap(True)
        self.lbl_upnp_status.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 11px; color: #94A3B8; "
            "background: transparent; border: none;"
        )
        self.lbl_upnp_status.setVisible(False)
        layout_kontrol.addWidget(self.lbl_upnp_status)

        # Yazılım & Dünya + Mod & Yedek özet satırları
        self.lbl_card_sw_hdr = QLabel("Yazılım & Dünya")
        self.lbl_card_sw_hdr.setStyleSheet(sub_style)
        layout_kontrol.addWidget(self.lbl_card_sw_hdr)

        sw_box = QFrame()
        sw_box.setObjectName("ServerSoftwareBox")
        sw_box.setCursor(Qt.PointingHandCursor)
        sw_box.setStyleSheet("""
            QFrame#ServerSoftwareBox {
                background-color: #0D0E18;
                border: 1px solid rgba(255, 255, 255, 0.06);
                border-radius: 8px;
            }
            QFrame#ServerSoftwareBox:hover {
                border: 1px solid rgba(255, 255, 255, 0.14);
            }
        """)
        sw_layout = QHBoxLayout(sw_box)
        sw_layout.setContentsMargins(10, 7, 10, 7)
        sw_layout.setSpacing(8)
        self.lbl_card_software = QLabel("Kontrol Ediliyor...")
        self.lbl_card_software.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 12px; font-weight: 700; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        self.lbl_card_software_sub = QLabel("Ayarlara git ➔")
        self.lbl_card_software_sub.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #94A3B8; "
            "background: transparent; border: none;"
        )
        self.summary_card_subs.append(self.lbl_card_software_sub)
        sw_layout.addWidget(self.lbl_card_software)
        sw_layout.addStretch()
        sw_layout.addWidget(self.lbl_card_software_sub)

        def _on_sw_click(event):
            if event.button() == Qt.LeftButton:
                self._shortcut_teleport_nav = True
                try:
                    SoundManager.get_instance().play_teleport()
                except Exception:
                    pass
                self.tab_bar.setCurrentRow(2)
                self._shortcut_teleport_nav = False

        sw_box.mousePressEvent = _on_sw_click
        layout_kontrol.addWidget(sw_box)

        cnt_box = QFrame()
        cnt_box.setObjectName("ServerContentBox")
        cnt_box.setCursor(Qt.PointingHandCursor)
        cnt_box.setStyleSheet("""
            QFrame#ServerContentBox {
                background-color: #0D0E18;
                border: 1px solid rgba(255, 255, 255, 0.06);
                border-radius: 8px;
            }
            QFrame#ServerContentBox:hover {
                border: 1px solid rgba(255, 255, 255, 0.14);
            }
        """)
        cnt_layout = QHBoxLayout(cnt_box)
        cnt_layout.setContentsMargins(10, 7, 10, 7)
        cnt_layout.setSpacing(8)
        self.lbl_card_cnt_hdr = QLabel("MOD & YEDEK")
        self.lbl_card_cnt_hdr.setVisible(False)
        self.lbl_card_content = QLabel("0 Mod • 0 Yedek")
        self.lbl_card_content.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 12px; font-weight: 600; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        self.lbl_card_content_sub = QLabel("Modlar & Yedekler ➔")
        self.lbl_card_content_sub.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #94A3B8; "
            "background: transparent; border: none;"
        )
        self.summary_card_subs.append(self.lbl_card_content_sub)
        cnt_layout.addWidget(self.lbl_card_content)
        cnt_layout.addStretch()
        cnt_layout.addWidget(self.lbl_card_content_sub)

        def _on_cnt_click(event):
            if event.button() == Qt.LeftButton:
                self._shortcut_teleport_nav = True
                try:
                    SoundManager.get_instance().play_teleport()
                except Exception:
                    pass
                self.tab_bar.setCurrentRow(5)
                self._shortcut_teleport_nav = False

        cnt_box.mousePressEvent = _on_cnt_click
        layout_kontrol.addWidget(cnt_box)

        # Bellek (RAM) GB ayarı
        ram_layout = QHBoxLayout()
        ram_layout.setSpacing(8)
        self.lbl_ram_gb = QLabel("Bellek (RAM) GB:")
        self.lbl_ram_gb.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 12px; font-weight: 600; "
            "color: #CBD5E1; background: transparent; border: none;"
        )
        ram_layout.addWidget(self.lbl_ram_gb)
        ram_layout.addStretch()
        self.ram_spinbox = QSpinBox()
        self.ram_spinbox.setRange(1, 16)
        self.ram_spinbox.setValue(4)
        self.ram_spinbox.setFixedWidth(84)
        self.ram_spinbox.setFixedHeight(30)
        self.ram_spinbox.setStyleSheet(_input_qss(mono=True, height=30))
        self.ram_spinbox.valueChanged.connect(self._on_ram_changed)
        ram_layout.addWidget(self.ram_spinbox)
        layout_kontrol.addLayout(ram_layout)

        # Sunucu yönetim butonları
        actions_row = QHBoxLayout()
        actions_row.setSpacing(8)
        self.btn_change_software = QPushButton("Yazılım Değiştir")
        self.btn_change_software.setCursor(Qt.PointingHandCursor)
        self.btn_change_software.setFixedHeight(32)
        self.btn_change_software.setStyleSheet(_btn_neutral_qss(height=32, padding="0 10px", font_size=12))
        self.btn_change_software.clicked.connect(lambda checked=False: self.open_software_dialog())
        actions_row.addWidget(self.btn_change_software, 1)

        self.btn_open_folder = QPushButton("Klasörü Aç")
        self.btn_open_folder.setCursor(Qt.PointingHandCursor)
        self.btn_open_folder.setFixedHeight(32)
        self.btn_open_folder.setStyleSheet(_btn_neutral_qss(height=32, padding="0 10px", font_size=12))
        self.btn_open_folder.clicked.connect(lambda checked=False: self.open_server_folder())
        actions_row.addWidget(self.btn_open_folder, 1)
        layout_kontrol.addLayout(actions_row)

        self.btn_delete_server = QPushButton("Sunucuyu Sil")
        self.btn_delete_server.setCursor(Qt.PointingHandCursor)
        self.btn_delete_server.setFixedHeight(32)
        self.btn_delete_server.setStyleSheet(_btn_danger_hover_qss(height=32, padding="0 12px", font_size=12))
        self.btn_delete_server.clicked.connect(lambda checked=False: self.delete_server())
        layout_kontrol.addWidget(self.btn_delete_server)

        layout_kontrol.addStretch(1)

        # Arkadaşlara katılım paketi butonu (siyan outline)
        self.btn_join_pack = QPushButton("Arkadaşlar için paket oluştur")
        self.btn_join_pack.setCursor(Qt.PointingHandCursor)
        self.btn_join_pack.setFixedHeight(38)
        self.btn_join_pack.setStyleSheet(_btn_cyan_outline_qss(height=38, padding="0 14px", font_size=13))
        self.btn_join_pack.setToolTip(
            "Sunucunun modlarını ve adresini, arkadaşlarının kurabileceği bir .mrpack dosyasına koyar."
        )
        self.btn_join_pack.clicked.connect(self.create_join_pack)
        layout_kontrol.addWidget(self.btn_join_pack)

        self.lbl_join_pack_hint = QLabel("Mod listesi ve adres tek dosyada paylaşılır.")
        self.lbl_join_pack_hint.setWordWrap(True)
        self.lbl_join_pack_hint.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 11px; color: #8391A7; "
            "background: transparent; border: none;"
        )
        layout_kontrol.addWidget(self.lbl_join_pack_hint)

        ctrl_scroll.setWidget(ctrl_inner)
        outer_kontrol.addWidget(ctrl_scroll, 1)
        body_row.addWidget(kontrol_container, 0)

        # Sağ Sütun: Çevrimiçi Oyuncular Kartı (At butonuyla) + Canlı Mini Konsol Kartı
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(12)

        online_card = QFrame()
        online_card.setObjectName("OnlinePlayersCard")
        online_card.setStyleSheet(CARD_STYLE % "OnlinePlayersCard")
        online_layout = QVBoxLayout(online_card)
        online_layout.setContentsMargins(14, 12, 14, 12)
        online_layout.setSpacing(8)

        online_hdr = QHBoxLayout()
        online_hdr.setSpacing(8)
        self.lbl_dash_players_title = QLabel("Çevrimiçi oyuncular")
        self.lbl_dash_players_title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 800; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        online_hdr.addWidget(self.lbl_dash_players_title)
        online_hdr.addStretch()

        self.btn_dash_all_players = QPushButton("Tümü")
        self.btn_dash_all_players.setCursor(Qt.PointingHandCursor)
        self.btn_dash_all_players.setStyleSheet("""
            QPushButton {
                background: transparent;
                color: #C4B5FD;
                border: none;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 600;
                padding: 2px 4px;
            }
            QPushButton:hover {
                color: #DDD6FE;
            }
        """)

        def _on_all_players(checked=False):
            self._shortcut_teleport_nav = True
            try:
                SoundManager.get_instance().play_teleport()
            except Exception:
                pass
            self.tab_bar.setCurrentRow(3)
            self._shortcut_teleport_nav = False

        self.btn_dash_all_players.clicked.connect(_on_all_players)
        online_hdr.addWidget(self.btn_dash_all_players)
        online_layout.addLayout(online_hdr)

        self._dash_players_box = QWidget()
        self._dash_players_box.setStyleSheet("background: transparent;")
        self._dash_players_layout = QVBoxLayout(self._dash_players_box)
        self._dash_players_layout.setContentsMargins(0, 0, 0, 0)
        self._dash_players_layout.setSpacing(6)

        self.lbl_dash_players_empty = QLabel("Şu an çevrimiçi oyuncu yok.")
        self.lbl_dash_players_empty.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #8391A7; "
            "background: transparent; border: none;"
        )
        self._dash_players_layout.addWidget(self.lbl_dash_players_empty)
        online_layout.addWidget(self._dash_players_box)
        right_col.addWidget(online_card, 0)

        # Alt Sağ Kart: Canlı Mini Konsol
        mini_console_frame = QFrame()
        mini_console_frame.setObjectName("MiniConsoleFrame")
        mini_console_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        mini_console_frame.setMinimumWidth(0)
        mini_console_frame.setStyleSheet(CARD_STYLE % "MiniConsoleFrame")
        mc_layout = QVBoxLayout(mini_console_frame)
        mc_layout.setContentsMargins(0, 0, 0, 0)
        mc_layout.setSpacing(0)

        mc_header_bar = QFrame()
        mc_header_bar.setObjectName("MiniConsoleHeader")
        mc_header_bar.setStyleSheet("""
            QFrame#MiniConsoleHeader {
                background: transparent;
                border: none;
                border-bottom: 1px solid rgba(255, 255, 255, 0.06);
            }
        """)
        mc_header = QHBoxLayout(mc_header_bar)
        mc_header.setContentsMargins(14, 10, 12, 10)
        mc_header.setSpacing(8)

        self.lbl_mc_title = QLabel("Konsol")
        self.lbl_mc_title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 800; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        mc_header.addWidget(self.lbl_mc_title)
        mc_header.addStretch()

        self.mini_chk_info = QCheckBox("INFO")
        self.mini_chk_info.setChecked(True)
        self.mini_chk_info.setStyleSheet(_filter_chk_qss("#22D3EE"))
        self.mini_chk_warn = QCheckBox("WARN")
        self.mini_chk_warn.setChecked(True)
        self.mini_chk_warn.setStyleSheet(_filter_chk_qss("#FBBF24"))
        self.mini_chk_error = QCheckBox("ERROR")
        self.mini_chk_error.setChecked(True)
        self.mini_chk_error.setStyleSheet(_filter_chk_qss("#F87171"))
        mc_header.addWidget(self.mini_chk_info)
        mc_header.addWidget(self.mini_chk_warn)
        mc_header.addWidget(self.mini_chk_error)

        self.btn_goto_console = QPushButton("Tam Konsol ➔")
        self.btn_goto_console.setCursor(Qt.PointingHandCursor)
        self.btn_goto_console.setFixedHeight(28)
        self.btn_goto_console.setStyleSheet(_btn_neutral_qss(height=28, padding="0 10px", font_size=12))

        def _on_goto_console(checked=False):
            self._shortcut_teleport_nav = True
            try:
                SoundManager.get_instance().play_teleport()
            except Exception:
                pass
            self.tab_bar.setCurrentRow(1)
            self._shortcut_teleport_nav = False

        self.btn_goto_console.clicked.connect(_on_goto_console)
        mc_header.addWidget(self.btn_goto_console)
        mc_layout.addWidget(mc_header_bar)

        self.mini_console = QPlainTextEdit()
        self.mini_console.setReadOnly(True)
        self.mini_console.setMinimumSize(0, 0)
        self.mini_console.setMaximumBlockCount(2000)
        self.mini_console.setPlaceholderText("Sunucu logları burada canlı olarak akacaktır...")
        self.mini_console.setStyleSheet("""
            QPlainTextEdit {
                background-color: #05060B;
                color: #CBD5E1;
                font-family: Consolas, monospace;
                font-size: 12px;
                border: none;
                padding: 10px 14px;
            }
        """)
        mc_layout.addWidget(self.mini_console, 1)

        mc_cmd_bar = QFrame()
        mc_cmd_bar.setObjectName("MiniConsoleCmdBar")
        mc_cmd_bar.setStyleSheet("""
            QFrame#MiniConsoleCmdBar {
                background: transparent;
                border: none;
                border-top: 1px solid rgba(255, 255, 255, 0.06);
            }
        """)
        mc_cmd_layout = QHBoxLayout(mc_cmd_bar)
        mc_cmd_layout.setContentsMargins(12, 10, 12, 10)
        mc_cmd_layout.setSpacing(8)

        self.lbl_mini_prompt = QLabel(">")
        self.lbl_mini_prompt.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 13px; font-weight: 700; "
            "color: #A855F7; background: transparent; border: none;"
        )
        mc_cmd_layout.addWidget(self.lbl_mini_prompt)

        self.mini_cmd_input = QLineEdit()
        self.mini_cmd_input.setMinimumWidth(0)
        self.mini_cmd_input.setFixedHeight(34)
        self.mini_cmd_input.setPlaceholderText("Sunucuya komut gönder... (örn: op isminiz)")
        self.mini_cmd_input.setStyleSheet(_input_qss(mono=True, height=34))
        self.mini_cmd_input.returnPressed.connect(self.send_mini_command)
        mc_cmd_layout.addWidget(self.mini_cmd_input, 1)

        self.btn_mini_send = QPushButton("Gönder")
        self.btn_mini_send.setCursor(Qt.PointingHandCursor)
        self.btn_mini_send.setFixedHeight(34)
        self.btn_mini_send.setStyleSheet(_btn_neutral_qss(height=34, padding="0 14px", font_size=12))
        self.btn_mini_send.clicked.connect(lambda checked=False: self.send_mini_command())
        mc_cmd_layout.addWidget(self.btn_mini_send)
        mc_layout.addWidget(mc_cmd_bar)

        right_col.addWidget(mini_console_frame, 1)
        body_row.addLayout(right_col, 1)
        page_kontrol_layout.addLayout(body_row, 1)
        self.stacked_widget.addWidget(page_kontrol)

    def _build_console_page(self):
        # 2. Sayfa: Konsol (Filtre pilleri + sayaçlar + arama + otomatik kaydırma + #05060B Consolas 12px)
        page_konsol = QWidget()
        page_konsol.setStyleSheet("background: transparent;")
        layout_konsol = QVBoxLayout(page_konsol)
        layout_konsol.setContentsMargins(0, 0, 0, 0)
        layout_konsol.setSpacing(0)

        console_card = QFrame()
        console_card.setObjectName("ServerConsoleCard")
        console_card.setStyleSheet(CARD_STYLE % "ServerConsoleCard")
        card_layout = QVBoxLayout(console_card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        filter_bar = QFrame()
        filter_bar.setObjectName("ConsoleFilterBar")
        filter_bar.setStyleSheet("""
            QFrame#ConsoleFilterBar {
                background: transparent;
                border: none;
                border-bottom: 1px solid rgba(255, 255, 255, 0.06);
            }
        """)
        filter_layout = QHBoxLayout(filter_bar)
        filter_layout.setContentsMargins(12, 10, 12, 10)
        filter_layout.setSpacing(6)

        self.btn_filter_all = QPushButton("Tümü")
        self.btn_filter_all.setCheckable(True)
        self.btn_filter_all.setChecked(True)
        self.btn_filter_all.setCursor(Qt.PointingHandCursor)
        self.btn_filter_all.setFixedHeight(28)
        self.btn_filter_all.setStyleSheet(_filter_pill_qss("#F1F5F9", "rgba(168, 85, 247, 0.55)"))
        self.btn_filter_all.clicked.connect(lambda checked=False: self._on_filter_all_clicked())

        self.chk_info = QPushButton("INFO 0")
        self.chk_info.setCheckable(True)
        self.chk_info.setChecked(True)
        self.chk_info.setCursor(Qt.PointingHandCursor)
        self.chk_info.setFixedHeight(28)
        self.chk_info.setStyleSheet(_filter_pill_qss("#CBD5E1", "rgba(34, 211, 238, 0.45)"))

        self.chk_warn = QPushButton("WARN 0")
        self.chk_warn.setCheckable(True)
        self.chk_warn.setChecked(True)
        self.chk_warn.setCursor(Qt.PointingHandCursor)
        self.chk_warn.setFixedHeight(28)
        self.chk_warn.setStyleSheet(_filter_pill_qss("#FBBF24", "rgba(251, 191, 36, 0.45)"))

        self.chk_error = QPushButton("ERROR 0")
        self.chk_error.setCheckable(True)
        self.chk_error.setChecked(True)
        self.chk_error.setCursor(Qt.PointingHandCursor)
        self.chk_error.setFixedHeight(28)
        self.chk_error.setStyleSheet(_filter_pill_qss("#F87171", "rgba(248, 113, 113, 0.45)"))

        filter_layout.addWidget(self.btn_filter_all)
        filter_layout.addWidget(self.chk_info)
        filter_layout.addWidget(self.chk_warn)
        filter_layout.addWidget(self.chk_error)
        filter_layout.addStretch(1)

        self.console_search_input = QLineEdit()
        self.console_search_input.setFixedHeight(28)
        self.console_search_input.setFixedWidth(220)
        self.console_search_input.setClearButtonEnabled(True)
        self.console_search_input.setPlaceholderText("Günlükte ara…")
        self.console_search_input.setStyleSheet(_input_qss(mono=False, height=28))
        # each refilter re-renders up to 2000 lines in both consoles; don't do it per keystroke
        self._console_search_timer = QTimer(self)
        self._console_search_timer.setSingleShot(True)
        self._console_search_timer.setInterval(200)
        self._console_search_timer.timeout.connect(self._refilter_consoles)
        self.console_search_input.textChanged.connect(lambda _txt="": self._console_search_timer.start())
        filter_layout.addWidget(self.console_search_input)

        self._autoscroll_enabled = True
        self.btn_autoscroll = QPushButton("Kaydır: açık")
        self.btn_autoscroll.setCheckable(True)
        self.btn_autoscroll.setChecked(True)
        self.btn_autoscroll.setCursor(Qt.PointingHandCursor)
        self.btn_autoscroll.setFixedHeight(28)
        self.btn_autoscroll.setStyleSheet(_btn_neutral_qss(height=28, padding="0 10px", font_size=12))
        self.btn_autoscroll.toggled.connect(lambda val=True: self._on_autoscroll_toggled(val))
        filter_layout.addWidget(self.btn_autoscroll)

        card_layout.addWidget(filter_bar)

        self._log_history = []
        self.chk_info.toggled.connect(lambda val=False: self._on_filter_toggled("info", val))
        self.chk_warn.toggled.connect(lambda val=False: self._on_filter_toggled("warn", val))
        self.chk_error.toggled.connect(lambda val=False: self._on_filter_toggled("error", val))
        self.mini_chk_info.toggled.connect(lambda val=False: self._on_filter_toggled("info", val))
        self.mini_chk_warn.toggled.connect(lambda val=False: self._on_filter_toggled("warn", val))
        self.mini_chk_error.toggled.connect(lambda val=False: self._on_filter_toggled("error", val))

        self.console_output = QPlainTextEdit()
        self.console_output.setReadOnly(True)
        self.console_output.setMaximumBlockCount(5000)
        self.console_output.setStyleSheet("""
            QPlainTextEdit {
                background-color: #05060B;
                color: #CBD5E1;
                font-family: Consolas, monospace;
                font-size: 12px;
                border: none;
                padding: 12px 16px;
            }
        """)
        card_layout.addWidget(self.console_output, 1)

        cmd_bar = QFrame()
        cmd_bar.setObjectName("ConsoleCmdBar")
        cmd_bar.setStyleSheet("""
            QFrame#ConsoleCmdBar {
                background: transparent;
                border: none;
                border-top: 1px solid rgba(255, 255, 255, 0.06);
            }
        """)
        cmd_layout = QHBoxLayout(cmd_bar)
        cmd_layout.setContentsMargins(12, 10, 12, 10)
        cmd_layout.setSpacing(8)

        self.lbl_cmd_prompt = QLabel(">")
        self.lbl_cmd_prompt.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 13px; font-weight: 700; "
            "color: #A855F7; background: transparent; border: none;"
        )
        cmd_layout.addWidget(self.lbl_cmd_prompt)

        self.cmd_input = QLineEdit()
        self.cmd_input.setFixedHeight(36)
        self.cmd_input.setPlaceholderText("Sunucuya komut gönder... (örn: op isminiz)")
        self.cmd_input.setStyleSheet(_input_qss(mono=True, height=36))
        self.cmd_input.returnPressed.connect(self.send_command)
        cmd_layout.addWidget(self.cmd_input, 1)

        self.btn_send = QPushButton("Gönder")
        self.btn_send.setCursor(Qt.PointingHandCursor)
        self.btn_send.setFixedHeight(36)
        self.btn_send.setStyleSheet(_btn_neutral_qss(height=36, padding="0 16px", font_size=13))
        self.btn_send.clicked.connect(lambda checked=False: self.send_command())
        cmd_layout.addWidget(self.btn_send)
        card_layout.addWidget(cmd_bar)

        layout_konsol.addWidget(console_card, 1)
        self.stacked_widget.addWidget(page_konsol)

    def _build_settings_page(self):
        # 3. Sayfa: Ayarlar (Kart içinde satır listesi)
        page_ayarlar = QWidget()
        page_ayarlar.setStyleSheet("background: transparent;")
        layout_ayarlar = QVBoxLayout(page_ayarlar)
        layout_ayarlar.setContentsMargins(0, 0, 0, 0)
        layout_ayarlar.setSpacing(0)

        settings_card = QFrame()
        settings_card.setObjectName("ServerSettingsCard")
        settings_card.setStyleSheet(CARD_STYLE % "ServerSettingsCard")
        card_layout = QVBoxLayout(settings_card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        hdr_bar = QFrame()
        hdr_bar.setObjectName("SettingsCardHeader")
        hdr_bar.setStyleSheet("""
            QFrame#SettingsCardHeader {
                background: transparent;
                border: none;
                border-bottom: 1px solid rgba(255, 255, 255, 0.06);
            }
        """)
        hdr_layout = QHBoxLayout(hdr_bar)
        hdr_layout.setContentsMargins(16, 12, 16, 12)
        hdr_layout.setSpacing(10)

        self.lbl_settings_title = QLabel("Sunucu Ayarları")
        self.lbl_settings_title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 800; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        hdr_layout.addWidget(self.lbl_settings_title)

        lbl_prop_chip = QLabel("server.properties")
        lbl_prop_chip.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 11px; color: #CBD5E1; "
            "background-color: #171A2B; border: 1px solid rgba(255, 255, 255, 0.07); "
            "border-radius: 6px; padding: 3px 8px;"
        )
        hdr_layout.addWidget(lbl_prop_chip)
        hdr_layout.addStretch()

        self.btn_save_settings = QPushButton("Ayarları Kaydet")
        self.btn_save_settings.setCursor(Qt.PointingHandCursor)
        self.btn_save_settings.setFixedHeight(34)
        self.btn_save_settings.setStyleSheet(_btn_cyan_outline_qss(height=34, padding="0 16px", font_size=13))
        self.btn_save_settings.clicked.connect(lambda checked=False: self.save_server_properties())
        hdr_layout.addWidget(self.btn_save_settings)
        card_layout.addWidget(hdr_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        rows_host = QWidget()
        rows_host.setStyleSheet("background: transparent;")
        rows_layout = QVBoxLayout(rows_host)
        rows_layout.setContentsMargins(16, 4, 16, 12)
        rows_layout.setSpacing(0)

        lbl_row_style = (
            "font-family: 'Segoe UI', sans-serif; font-size: 13px; font-weight: 600; "
            "color: #CBD5E1; background: transparent; border: none;"
        )
        in_text_qss = _input_qss(mono=False, height=34)
        in_mono_qss = _input_qss(mono=True, height=34)
        chk_setting_qss = """
            QCheckBox {
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                font-weight: 600;
                color: #F1F5F9;
                background: transparent;
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid rgba(255, 255, 255, 0.16);
                background-color: #0D0E18;
            }
            QCheckBox::indicator:checked {
                background-color: #171A2B;
                border: 1px solid #22D3EE;
            }
        """

        def _add_prop_row(label_widget, field_widget, last=False):
            row_frame = QFrame()
            row_frame.setObjectName("SettingsPropRow")
            border_bottom = "none" if last else "1px solid rgba(255, 255, 255, 0.05)"
            row_frame.setStyleSheet(f"""
                QFrame#SettingsPropRow {{
                    background: transparent;
                    border: none;
                    border-bottom: {border_bottom};
                }}
            """)
            r_layout = QHBoxLayout(row_frame)
            r_layout.setContentsMargins(0, 9, 0, 9)
            r_layout.setSpacing(12)
            label_widget.setStyleSheet(lbl_row_style)
            r_layout.addWidget(label_widget, 1)
            field_widget.setFixedWidth(280)
            r_layout.addWidget(field_widget, 0, Qt.AlignRight)
            rows_layout.addWidget(row_frame)

        # How the server looks in the game's multiplayer list: what other players see before joining
        list_entry = QFrame()
        list_entry.setObjectName("ServerListEntry")
        list_entry.setStyleSheet("QFrame#ServerListEntry { background-color: #05060A; border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px; }")
        entry_layout = QHBoxLayout(list_entry)
        entry_layout.setContentsMargins(10, 10, 14, 10)
        entry_layout.setSpacing(12)
        self.lbl_list_icon = QLabel()
        self.lbl_list_icon.setFixedSize(64, 64)
        entry_layout.addWidget(self.lbl_list_icon)
        entry_text = QVBoxLayout()
        entry_text.setSpacing(4)
        self.lbl_list_name = QLabel()
        self.lbl_list_name.setTextFormat(Qt.PlainText)
        self.lbl_list_name.setStyleSheet("font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 600; color: #FFFFFF; background: transparent; border: none;")
        self.lbl_list_motd = QLabel()
        self.lbl_list_motd.setTextFormat(Qt.RichText)
        self.lbl_list_motd.setMinimumWidth(1)  # a long description is cut like in the game instead of widening the page
        self.lbl_list_motd.setStyleSheet("font-family: 'Segoe UI', sans-serif; font-size: 13px; background: transparent; border: none;")
        entry_text.addWidget(self.lbl_list_name)
        entry_text.addWidget(self.lbl_list_motd)
        entry_layout.addLayout(entry_text, 1)
        self.lbl_list_players = QLabel()
        self.lbl_list_players.setStyleSheet("font-family: 'Segoe UI', sans-serif; font-size: 13px; color: #AAAAAA; background: transparent; border: none;")
        entry_layout.addWidget(self.lbl_list_players, 0, Qt.AlignTop)

        self.lbl_list_title = QLabel("Minecraft sunucu listesindeki görünüm")
        self.lbl_list_title.setStyleSheet(lbl_row_style)
        rows_layout.addSpacing(10)
        rows_layout.addWidget(self.lbl_list_title)
        rows_layout.addSpacing(8)
        rows_layout.addWidget(list_entry)
        rows_layout.addSpacing(6)

        icon_buttons = QWidget()
        icon_layout = QHBoxLayout(icon_buttons)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        icon_layout.setSpacing(8)
        self.btn_choose_icon = QPushButton("Resim Seç...")
        self.btn_remove_icon = QPushButton("Kaldır")
        for btn, handler in ((self.btn_choose_icon, self.choose_server_icon), (self.btn_remove_icon, self.remove_server_icon)):
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(_btn_neutral_qss(height=34, padding="0 12px", font_size=13))
            btn.clicked.connect(lambda checked=False, h=handler: h())
            icon_layout.addWidget(btn, 1)
        self.lbl_prop_icon = QLabel("Sunucu Simgesi:")
        _add_prop_row(self.lbl_prop_icon, icon_buttons)

        self.line_motd = QLineEdit()
        self.line_motd.setText("A Minecraft Server")
        self.line_motd.setPlaceholderText("Sunucu açıklaması...")
        self.line_motd.setStyleSheet(in_text_qss)
        self.lbl_prop_motd = QLabel("Açıklama (MOTD):")
        _add_prop_row(self.lbl_prop_motd, self.line_motd)

        self.line_motd2 = QLineEdit()
        self.line_motd2.setPlaceholderText("Boş bırakılabilir")
        self.line_motd2.setStyleSheet(in_text_qss)
        self.lbl_prop_motd2 = QLabel("Açıklama, 2. Satır:")
        _add_prop_row(self.lbl_prop_motd2, self.line_motd2)

        self.spin_max_players = QSpinBox()
        self.spin_max_players.setRange(1, 2147483647)  # the game's own limit: a smaller one would change the file on save
        self.spin_max_players.setValue(20)
        self.spin_max_players.setStyleSheet(in_mono_qss)
        self.lbl_prop_max_players = QLabel("Maksimum Oyuncu:")
        _add_prop_row(self.lbl_prop_max_players, self.spin_max_players)

        self.spin_view_distance = QSpinBox()
        self.spin_view_distance.setRange(2, 32)
        self.spin_view_distance.setValue(10)
        self.spin_view_distance.setStyleSheet(in_mono_qss)
        self.lbl_prop_view_dist = QLabel("Görüş Mesafesi:")
        _add_prop_row(self.lbl_prop_view_dist, self.spin_view_distance)

        self.combo_difficulty = QComboBox()
        self.combo_difficulty.addItems(["peaceful", "easy", "normal", "hard"])
        self.combo_difficulty.setCurrentText("easy")
        self.combo_difficulty.setStyleSheet(in_text_qss)
        self.lbl_prop_difficulty = QLabel("Zorluk:")
        _add_prop_row(self.lbl_prop_difficulty, self.combo_difficulty)

        self.line_seed = QLineEdit()
        self.line_seed.setPlaceholderText("Rastgele (Boş bırakın)")
        self.line_seed.setStyleSheet(in_mono_qss)
        self.lbl_prop_seed = QLabel("Dünya Seed'i:")
        _add_prop_row(self.lbl_prop_seed, self.line_seed)

        self.line_level_name = QLineEdit()
        self.line_level_name.setText("world")
        self.line_level_name.setPlaceholderText("world")
        self.line_level_name.setStyleSheet(in_mono_qss)
        self.lbl_prop_level_name = QLabel("Dünya (Klasör) Adı:")
        _add_prop_row(self.lbl_prop_level_name, self.line_level_name)

        self.combo_gamemode = QComboBox()
        self.combo_gamemode.addItems(["survival", "creative", "adventure", "spectator"])
        self.combo_gamemode.setCurrentText("survival")
        self.combo_gamemode.setStyleSheet(in_text_qss)
        self.lbl_prop_gamemode = QLabel("Oyun Modu:")
        _add_prop_row(self.lbl_prop_gamemode, self.combo_gamemode)

        self.spin_spawn_protection = QSpinBox()
        self.spin_spawn_protection.setRange(0, 2147483647)
        self.spin_spawn_protection.setValue(16)
        self.spin_spawn_protection.setStyleSheet(in_mono_qss)
        self.lbl_prop_spawn_prot = QLabel("Spawn Koruma Yarıçapı:")
        _add_prop_row(self.lbl_prop_spawn_prot, self.spin_spawn_protection)

        self.spin_sim_distance = QSpinBox()
        self.spin_sim_distance.setRange(2, 32)
        self.spin_sim_distance.setValue(10)
        self.spin_sim_distance.setStyleSheet(in_mono_qss)
        self.lbl_prop_sim_dist = QLabel("Simülasyon Mesafesi:")
        _add_prop_row(self.lbl_prop_sim_dist, self.spin_sim_distance)

        self.chk_crack = QCheckBox("Aktif (online-mode=false)")
        self.chk_crack.setStyleSheet(chk_setting_qss)
        self.lbl_prop_crack = QLabel("Crackli Giriş:")
        _add_prop_row(self.lbl_prop_crack, self.chk_crack)

        self.chk_pvp = QCheckBox("Aktif")
        self.chk_pvp.setChecked(True)
        self.chk_pvp.setStyleSheet(chk_setting_qss)
        self.lbl_prop_pvp = QLabel("PVP:")
        _add_prop_row(self.lbl_prop_pvp, self.chk_pvp, last=True)

        self._motd_palette_actions = []
        for line in (self.line_motd, self.line_motd2):
            action = line.addAction(self._palette_icon(), QLineEdit.TrailingPosition)
            action.triggered.connect(lambda checked=False, field=line: self.open_motd_palette(field))
            self._motd_palette_actions.append(action)

        for signal in (self.line_motd.textChanged, self.line_motd2.textChanged, self.spin_max_players.valueChanged):
            signal.connect(lambda _=None: self.refresh_list_preview())

        rows_layout.addStretch()
        scroll.setWidget(rows_host)
        card_layout.addWidget(scroll, 1)

        layout_ayarlar.addWidget(settings_card, 1)
        self.stacked_widget.addWidget(page_ayarlar)

    def _build_players_page(self):
        # 4. Sayfa: Oyuncular (Çevrimiçi oyuncu satırlarında inline "At" butonu + alt toplu aksiyonlar)
        page_oyuncular = QWidget()
        page_oyuncular.setStyleSheet("background: transparent;")
        layout_oyuncular = QVBoxLayout(page_oyuncular)
        layout_oyuncular.setContentsMargins(0, 0, 0, 0)
        layout_oyuncular.setSpacing(0)

        players_card = QFrame()
        players_card.setObjectName("ServerPlayersCard")
        players_card.setStyleSheet(CARD_STYLE % "ServerPlayersCard")
        card_layout = QVBoxLayout(players_card)
        card_layout.setContentsMargins(16, 16, 16, 16)
        card_layout.setSpacing(12)

        self.lbl_online_count = QLabel(tx("Online", "Çevrimiçi") + ": 0")
        self.lbl_online_count.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 800; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        card_layout.addWidget(self.lbl_online_count)

        self.player_list = QListWidget()
        # The row widget draws the player; the item's own text is only for screen readers and must stay unseen
        self.player_list.setStyleSheet(_row_list_qss(mono=False) + "QListWidget::item, QListWidget::item:hover, QListWidget::item:selected { color: transparent; }")
        card_layout.addWidget(self.player_list, 1)
        self._player_empty_hint = _EmptyListHint(self.player_list, "No players yet. Players who join the server will appear here.", "Henüz oyuncu yok. Sunucuya katılan oyuncular burada görünür.")

        player_buttons_layout = QHBoxLayout()
        player_buttons_layout.setSpacing(8)
        self.btn_op = QPushButton("OP Ver/Al")
        self.btn_op.setCursor(Qt.PointingHandCursor)
        self.btn_op.setFixedHeight(36)
        self.btn_op.setStyleSheet(_btn_amber_hover_qss(height=36))
        self.btn_op.clicked.connect(lambda checked=False: self.toggle_op_player())

        self.btn_msg = QPushButton("Mesaj Gönder")
        self.btn_msg.setCursor(Qt.PointingHandCursor)
        self.btn_msg.setFixedHeight(36)
        self.btn_msg.setStyleSheet(_btn_neutral_qss(height=36))
        self.btn_msg.clicked.connect(lambda checked=False: self.send_message_to_player())

        self.btn_kick = QPushButton("Oyundan At")
        self.btn_kick.setCursor(Qt.PointingHandCursor)
        self.btn_kick.setFixedHeight(36)
        self.btn_kick.setStyleSheet(_btn_danger_hover_qss(height=36))
        self.btn_kick.clicked.connect(lambda checked=False: self.execute_player_command("kick"))

        self.btn_ban = QPushButton("Uzaklaştır (Ban)")
        self.btn_ban.setCursor(Qt.PointingHandCursor)
        self.btn_ban.setFixedHeight(36)
        self.btn_ban.setStyleSheet(_btn_danger_hover_qss(height=36))
        self.btn_ban.clicked.connect(lambda checked=False: self.execute_player_command("ban"))

        self.btn_whitelist = QPushButton("Beyaz Liste")
        self.btn_whitelist.setCursor(Qt.PointingHandCursor)
        self.btn_whitelist.setFixedHeight(36)
        self.btn_whitelist.setStyleSheet(_btn_neutral_qss(height=36))
        self.btn_whitelist.clicked.connect(lambda checked=False: self.open_whitelist())

        player_buttons_layout.addWidget(self.btn_op)
        player_buttons_layout.addWidget(self.btn_msg)
        player_buttons_layout.addWidget(self.btn_kick)
        player_buttons_layout.addWidget(self.btn_ban)
        player_buttons_layout.addWidget(self.btn_whitelist)

        card_layout.addLayout(player_buttons_layout)
        layout_oyuncular.addWidget(players_card, 1)
        self.stacked_widget.addWidget(page_oyuncular)

    def _build_backups_page(self):
        # 5. Sayfa: Yedekler
        page_yedekler = QWidget()
        page_yedekler.setStyleSheet("background: transparent;")
        layout_yedekler = QVBoxLayout(page_yedekler)
        layout_yedekler.setContentsMargins(0, 0, 0, 0)
        layout_yedekler.setSpacing(0)

        backups_card = QFrame()
        backups_card.setObjectName("ServerBackupsCard")
        backups_card.setStyleSheet(CARD_STYLE % "ServerBackupsCard")
        card_layout = QVBoxLayout(backups_card)
        card_layout.setContentsMargins(16, 16, 16, 16)
        card_layout.setSpacing(10)

        self.lbl_yedek_title = QLabel("Sunucu Yedekleri")
        self.lbl_yedek_title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 800; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        card_layout.addWidget(self.lbl_yedek_title)

        self.lbl_yedek_info = QLabel("Sunucu klasörünüzdeki world, plugins, mods, config, kubejs ve ayar dosyalarını yedekler.")
        self.lbl_yedek_info.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #94A3B8; "
            "background: transparent; border: none;"
        )
        self.lbl_yedek_info.setWordWrap(True)
        card_layout.addWidget(self.lbl_yedek_info)

        self.backup_list = QListWidget()
        self.backup_list.setStyleSheet(_row_list_qss(mono=True))
        card_layout.addWidget(self.backup_list, 1)
        self._backup_empty_hint = _EmptyListHint(self.backup_list, "No backups yet. Use \"Take New Backup\" below to create one.", "Henüz yedek yok. Oluşturmak için aşağıdaki \"Yeni Yedek Al\" düğmesini kullan.")

        self.chk_delete_local = QCheckBox("Yedek Drive'a yüklendikten sonra bilgisayarımdaki kopyayı sil")
        self.chk_delete_local.setChecked(False)
        self.chk_delete_local.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.chk_delete_local.setStyleSheet(
            "QCheckBox { font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #CBD5E1; background: transparent; spacing: 8px; }"
        )
        card_layout.addWidget(self.chk_delete_local)

        yedek_btn_layout = QHBoxLayout()
        yedek_btn_layout.setSpacing(8)
        self.btn_take_backup = QPushButton("Yeni Yedek Al")
        self.btn_take_backup.setCursor(Qt.PointingHandCursor)
        self.btn_take_backup.setFixedHeight(36)
        self.btn_take_backup.setStyleSheet(_btn_cyan_outline_qss(height=36))
        self.btn_take_backup.clicked.connect(self.take_backup)

        self.btn_restore_backup = QPushButton("Geri Yükle")
        self.btn_restore_backup.setCursor(Qt.PointingHandCursor)
        self.btn_restore_backup.setFixedHeight(36)
        self.btn_restore_backup.setStyleSheet(_btn_amber_hover_qss(height=36))
        self.btn_restore_backup.clicked.connect(lambda checked=False: self.restore_backup())

        self.btn_delete_backup = QPushButton(tx("Delete Backup", "Yedeği Sil"))
        self.btn_delete_backup.setCursor(Qt.PointingHandCursor)
        self.btn_delete_backup.setFixedHeight(36)
        self.btn_delete_backup.setStyleSheet(_btn_danger_hover_qss(height=36))
        self.btn_delete_backup.clicked.connect(lambda checked=False: self.delete_backup())

        yedek_btn_layout.addWidget(self.btn_take_backup)
        yedek_btn_layout.addWidget(self.btn_restore_backup)
        yedek_btn_layout.addWidget(self.btn_delete_backup)
        card_layout.addLayout(yedek_btn_layout)

        layout_yedekler.addWidget(backups_card, 1)
        self.stacked_widget.addWidget(page_yedekler)

    def _build_mods_page(self):
        # 6. Sayfa: Modlar/Eklentiler (Sol: Modrinth arama | Sağ: Yüklü modlar/eklentiler)
        page_modlar = QWidget()
        page_modlar.setStyleSheet("background: transparent;")
        layout_modlar = QHBoxLayout(page_modlar)
        layout_modlar.setContentsMargins(0, 0, 0, 0)
        layout_modlar.setSpacing(12)

        mods_card = QFrame()
        mods_card.setObjectName("ServerModsCard")
        mods_card.setStyleSheet(CARD_STYLE % "ServerModsCard")
        card_layout = QVBoxLayout(mods_card)
        card_layout.setContentsMargins(16, 16, 16, 16)
        card_layout.setSpacing(10)

        self.lbl_mod_title = QLabel("Modrinth'den Mod/Eklenti İndir")
        self.lbl_mod_title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 800; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        card_layout.addWidget(self.lbl_mod_title)

        search_layout = QHBoxLayout()
        search_layout.setSpacing(8)
        self.mod_search_input = QLineEdit()
        self.mod_search_input.setFixedHeight(36)
        self.mod_search_input.setPlaceholderText("Mod veya Eklenti ara...")
        self.mod_search_input.setStyleSheet(_input_qss(mono=False, height=36))
        self.mod_search_input.returnPressed.connect(self.search_modrinth)

        self.mod_type_combo = QComboBox()
        self.mod_type_combo.addItems(["Mod", "Plugin"])
        self.mod_type_combo.setFixedHeight(36)
        self.mod_type_combo.setMinimumWidth(104)
        self.mod_type_combo.setStyleSheet(_input_qss(mono=False, height=36))

        self.btn_search_mod = QPushButton("Ara")
        self.btn_search_mod.setCursor(Qt.PointingHandCursor)
        self.btn_search_mod.setFixedHeight(36)
        self.btn_search_mod.setStyleSheet(_btn_neutral_qss(height=36))
        self.btn_search_mod.clicked.connect(lambda checked=False: self.search_modrinth())

        search_layout.addWidget(self.mod_search_input, 1)
        search_layout.addWidget(self.mod_type_combo)
        search_layout.addWidget(self.btn_search_mod)
        card_layout.addLayout(search_layout)

        self.mod_result_list = QListWidget()
        self.mod_result_list.setStyleSheet(_row_list_qss(mono=False))
        card_layout.addWidget(self.mod_result_list, 1)
        self._mod_empty_hint = _EmptyListHint(self.mod_result_list, "Search Modrinth above to find mods or plugins for this server.", "Bu sunucu için mod veya eklenti bulmak için yukarıda Modrinth'te ara.")

        footer_row = QHBoxLayout()
        footer_row.setSpacing(10)
        self.lbl_mod_status = QLabel("")
        self.lbl_mod_status.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #94A3B8; "
            "background: transparent; border: none;"
        )
        self.lbl_mod_status.setWordWrap(True)  # a warning can be longer than the row
        footer_row.addWidget(self.lbl_mod_status, 1)

        self.btn_download_mod = QPushButton("İndir ve Kur")
        self.btn_download_mod.setCursor(Qt.PointingHandCursor)
        self.btn_download_mod.setFixedHeight(36)
        self.btn_download_mod.setStyleSheet(_btn_cyan_outline_qss(height=36))
        self.btn_download_mod.clicked.connect(lambda checked=False: self.download_modrinth_project())
        footer_row.addWidget(self.btn_download_mod)
        card_layout.addLayout(footer_row)

        installed_card = QFrame()
        installed_card.setObjectName("ServerInstalledModsCard")
        installed_card.setStyleSheet(CARD_STYLE % "ServerInstalledModsCard")
        inst_layout = QVBoxLayout(installed_card)
        inst_layout.setContentsMargins(16, 16, 16, 16)
        inst_layout.setSpacing(10)

        self.lbl_installed_mods_title = QLabel(tx("Installed Mods / Plugins", "Yüklü Modlar / Eklentiler"))
        self.lbl_installed_mods_title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 800; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        inst_layout.addWidget(self.lbl_installed_mods_title)

        self.installed_mod_list = QListWidget()
        # compact rows: servers carry hundreds of jars, and the global card-style items fit ~9 per screen
        self.installed_mod_list.setStyleSheet(_row_list_qss(mono=False) + """
            QListWidget::item { margin: 0px; padding: 5px 10px; background: transparent; border: none;
                                border-bottom: 1px solid rgba(255, 255, 255, 0.05); border-radius: 0px; }
            QListWidget::item:selected { background-color: #1E2235; border: none; }
        """)
        self.installed_mod_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.installed_mod_list.setTextElideMode(Qt.ElideMiddle)
        self.installed_mod_list.setUniformItemSizes(True)
        inst_layout.addWidget(self.installed_mod_list, 1)
        self._installed_mod_empty_hint = _EmptyListHint(
            self.installed_mod_list,
            "No mods or plugins installed yet.",
            "Henüz yüklü mod veya eklenti yok.",
        )

        inst_btn_row = QHBoxLayout()
        inst_btn_row.setSpacing(8)
        self.btn_open_mods_folder = QPushButton(tx("Open Folder", "Klasörü Aç"))
        self.btn_open_mods_folder.setCursor(Qt.PointingHandCursor)
        self.btn_open_mods_folder.setFixedHeight(36)
        self.btn_open_mods_folder.setStyleSheet(_btn_neutral_qss(height=36))
        self.btn_open_mods_folder.clicked.connect(lambda checked=False: self.open_installed_mods_folder())

        self.btn_remove_installed_mod = QPushButton(tx("Remove", "Kaldır"))
        self.btn_remove_installed_mod.setCursor(Qt.PointingHandCursor)
        self.btn_remove_installed_mod.setFixedHeight(36)
        self.btn_remove_installed_mod.setStyleSheet(_btn_danger_hover_qss(height=36))
        self.btn_remove_installed_mod.clicked.connect(lambda checked=False: self.remove_installed_mod())

        inst_btn_row.addWidget(self.btn_open_mods_folder, 1)
        inst_btn_row.addWidget(self.btn_remove_installed_mod, 1)
        inst_layout.addLayout(inst_btn_row)

        layout_modlar.addWidget(mods_card, 3)
        layout_modlar.addWidget(installed_card, 2)
        self.stacked_widget.addWidget(page_modlar)
