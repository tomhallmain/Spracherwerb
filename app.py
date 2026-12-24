import sys
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                             QHBoxLayout, QPushButton, QSplitter)
from PySide6.QtCore import Qt

from lib.multi_display import SmartMainWindow
from Spracherwerb.learning.session_controller import SessionController
from Spracherwerb.blacklist import Blacklist
from ui.blacklist_window import BlacklistWindow
from ui.media_frame import MediaFrame
from ui.interaction_panel import InteractionPanel
from ui.config_panel import ConfigPanel
from ui.settings_window import SettingsWindow
from ui.translations_window import TranslationsWindow
from ui.app_style import AppStyle
from ui.app_actions import AppActions
from Spracherwerb.persistence.app_info_cache import app_info_cache
from lib.translations import _


class MainWindow(SmartMainWindow):
    def __init__(self):
        super().__init__(geometry_store=app_info_cache)
        self.setWindowTitle("Spracherwerb")
        self.setMinimumSize(1200, 800)
        
        # Initialize AppActions
        self.app_actions = AppActions(
            # ... other callbacks ...
            open_translations_callback=self.open_translations_window,
            open_settings_callback=self.open_settings_window,
            open_blacklist_callback=self.open_blacklist_window
        )
        self.settings_window = None
        self.blacklist_window = None
        
        # Apply global styling
        self.setStyleSheet(AppStyle.get_global_stylesheet())
        self.setPalette(AppStyle.apply_theme_to_palette(self.palette()))
        
        # Create central widget and main layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        
        # Create splitter for resizable panels
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(1)
        splitter.setStyleSheet("""
            QSplitter::handle {
                background-color: #3a3a3a;
            }
        """)
        
        # Before the first activity starts, which can already ask the LLM.
        Blacklist.load()

        # Session/engine wiring for the interaction panel
        self.session_controller = SessionController()

        # Create panels
        self.config_panel = ConfigPanel(app_actions=self.app_actions)
        self.media_frame = MediaFrame()
        self.interaction_panel = InteractionPanel(session_controller=self.session_controller)

        # Switching modes starts that activity; changing language resets the
        # session so the next activity picks up the new language pair; any
        # media an activity turn produces (e.g. VisualVocabulary images)
        # goes to the dedicated media frame.
        self.config_panel.activity_mode_changed.connect(self.interaction_panel.start_activity)
        # Clear on a mode switch so one activity's image is not left stranded
        # under the next activity's lesson.
        self.config_panel.activity_mode_changed.connect(
            lambda _activity_type: self.media_frame.clear())
        self.config_panel.languages_changed.connect(self.session_controller.reset)
        self.interaction_panel.media_ready.connect(self.media_frame.show_media)
        # Progress for a picture the current turn is waiting on, so the frame
        # says something while Teikr works rather than sitting blank.
        self.session_controller.set_media_listener(
            self.interaction_panel.handle_media_event)
        self.interaction_panel.media_pending.connect(self.media_frame.show_pending)
        self.interaction_panel.media_unavailable.connect(self.media_frame.clear)
        initial_mode = self.config_panel.current_activity_type()
        if initial_mode:
            self.interaction_panel.start_activity(initial_mode)

        # Add panels to splitter
        splitter.addWidget(self.config_panel)
        splitter.addWidget(self.media_frame)
        splitter.addWidget(self.interaction_panel)
        
        # Set initial sizes
        splitter.setSizes([250, 600, 350])
        
        # Add splitter to main layout
        main_layout.addWidget(splitter)
        
        # Create toggle button for config panel
        self.toggle_config = QPushButton("◀")
        self.toggle_config.setFixedSize(20, 20)
        self.toggle_config.clicked.connect(self.toggle_config_panel)
        self.toggle_config.setStyleSheet("""
            QPushButton {
                background-color: #2a2a2a;
                color: white;
                border: none;
                border-radius: 0;
            }
            QPushButton:hover {
                background-color: #3a3a3a;
            }
        """)
        
        # Add toggle button to layout
        main_layout.addWidget(self.toggle_config)
        
        # Restore window position/size from app_info_cache (must be after UI setup)
        self.restore_window_geometry()
    
    def open_translations_window(self):
        """Open the translations window."""
        translations_window = TranslationsWindow(self)
        # Connect config panel's language change signal to translations window
        self.config_panel.languages_changed.connect(translations_window.update_language_display)
        translations_window.show()
    
    def open_settings_window(self):
        """Open the settings window, or bring the open one to the front."""
        if self.settings_window is not None:
            if self.settings_window.isVisible():
                self.settings_window.raise_()
                self.settings_window.activateWindow()
                return
            self.settings_window.deleteLater()
        self.settings_window = SettingsWindow(self)
        self.settings_window.session_settings_changed.connect(
            self.session_controller.use_new_session_for_next_activity)
        self.settings_window.show()

    def open_blacklist_window(self):
        """Open the blacklist window, or bring the open one to the front."""
        if self.blacklist_window is not None:
            if self.blacklist_window.isVisible():
                self.blacklist_window.raise_()
                self.blacklist_window.activateWindow()
                return
            self.blacklist_window.deleteLater()
        self.blacklist_window = BlacklistWindow(self)
        self.blacklist_window.show()

    def toggle_config_panel(self):
        """Toggle visibility of the configuration panel"""
        if self.config_panel.isVisible():
            self.config_panel.hide()
            self.toggle_config.setText("▶")
        else:
            self.config_panel.show()
            self.toggle_config.setText("◀")
    
    def closeEvent(self, event):
        """Handle window close event - ensure position_data is saved and app_info_cache is stored"""
        # Call parent closeEvent first so SmartMainWindow saves position_data into app_info_cache
        super().closeEvent(event)
        # MediaFrame is a child in a splitter, so Qt delivers it no close
        # event of its own -- it needs releasing from here or VLC keeps playing.
        try:
            self.media_frame.release_media()
        except Exception as e:
            from lib.logging_setup import get_logger
            get_logger(__name__).error(_("Error releasing media frame on close: {0}").format(e))
        # Then persist the cache (including the position_data just saved by parent)
        try:
            app_info_cache.store()
        except Exception as e:
            from lib.logging_setup import get_logger
            logger = get_logger(__name__)
            logger.error(_("Error storing app_info_cache on window close: {0}").format(e))


if __name__ == "__main__":
    # Load app_info_cache at startup (though it's already loaded in __init__, this is explicit)
    try:
        app_info_cache.load()
    except Exception as e:
        from lib.logging_setup import get_logger
        logger = get_logger(__name__)
        logger.warning(_("Error loading app_info_cache at startup: {0}").format(e))
    
    app = QApplication(sys.argv)
    
    # Ensure app_info_cache is stored when application is about to quit
    def store_cache_on_quit():
        try:
            app_info_cache.store()
        except Exception as e:
            from lib.logging_setup import get_logger
            logger = get_logger(__name__)
            logger.error(_("Error storing app_info_cache on application quit: {0}").format(e))
    
    app.aboutToQuit.connect(store_cache_on_quit)
    
    # Apply global application styling
    app.setStyleSheet(AppStyle.get_global_stylesheet())
    app.setPalette(AppStyle.apply_theme_to_palette(app.palette()))
    
    window = MainWindow()
    window.show()
    sys.exit(app.exec()) 