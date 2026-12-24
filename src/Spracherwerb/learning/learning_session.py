from typing import Optional, Dict, Any, Callable
import time

from .session_config import SessionConfig
from .learning_engine import LearningEngine
from .session_context import SessionContext, UserAction
from lib.logging_setup import get_logger
from lib.translations import _

logger = get_logger(__name__)


class LearningSession:
    """Represents a single language learning session"""
    
    def __init__(
        self,
        session_config: SessionConfig,
        callbacks: Optional[Dict[str, Callable]] = None
    ):
        self.config = session_config
        self.state = SessionContext(
            start_time=time.time(),
            activities_completed=[],
            vocabulary_learned=[],
            grammar_points_covered=[],
            time_spent=0
        )
        self.learning_engine = None
        self._setup_callbacks(callbacks)
        
    def _setup_callbacks(self, callbacks: Optional[Dict[str, Callable]]) -> None:
        """Setup callbacks for session events"""
        callbacks = callbacks or {}
        self.callbacks = {
            'activity_started': callbacks.get('activity_started'),
            'activity_completed': callbacks.get('activity_completed'),
            'user_response_processed': callbacks.get('user_response_processed'),
            'media_generated': callbacks.get('media_generated'),
            'error_occurred': callbacks.get('error_occurred')
        }
        
    def start(self) -> None:
        """Start the learning session"""
        try:
            if not self.config.validate():
                raise Exception("Invalid session configuration")
                
            self.learning_engine = LearningEngine(self.config, self.state)
            
            logger.info("Started new learning session")
            
        except Exception as e:
            logger.exception(_("Failed to start learning session: {0}").format(str(e)))
            if self.callbacks.get('error_occurred'):
                self.callbacks['error_occurred'](str(e))
            raise
            
    def start_activity(self, activity_type: str) -> Dict[str, Any]:
        """Start a new learning activity"""
        try:
            if not self.learning_engine:
                raise Exception("Session not started")
                
            result = self.learning_engine.start_activity(activity_type)
            
            if self.callbacks.get('activity_started'):
                self.callbacks['activity_started'](activity_type, result)
                
            return result
            
        except Exception as e:
            logger.exception(_("Failed to start activity {0}: {1}").format(activity_type, str(e)))
            if self.callbacks.get('error_occurred'):
                self.callbacks['error_occurred'](str(e))
            raise
            
    def process_user_response(self, response: str) -> Dict[str, Any]:
        """Process a user's response to the current activity"""
        try:
            if not self.learning_engine:
                raise Exception("Session not started")
                
            result = self.learning_engine.process_user_response(response)
            
            if self.callbacks.get('user_response_processed'):
                self.callbacks['user_response_processed'](result)
                
            return result
            
        except Exception as e:
            logger.exception(_("Failed to process user response: {0}").format(str(e)))
            if self.callbacks.get('error_occurred'):
                self.callbacks['error_occurred'](str(e))
            raise
            
    def generate_media(self, content: str) -> Optional[str]:
        """Generate media content for the current activity"""
        try:
            if not self.learning_engine:
                raise Exception("Session not started")
                
            media_path = self.learning_engine.generate_media(content)
            
            if media_path and self.callbacks.get('media_generated'):
                self.callbacks['media_generated'](media_path)
                
            return media_path
            
        except Exception as e:
            logger.exception(_("Failed to generate media: {0}").format(str(e)))
            if self.callbacks.get('error_occurred'):
                self.callbacks['error_occurred'](str(e))
            return None
            
    def complete_current_activity(self) -> Dict[str, Any]:
        """Complete the current activity"""
        try:
            if not self.learning_engine:
                raise Exception("Session not started")
                
            results = self.learning_engine.complete_activity()
            
            if self.callbacks.get('activity_completed'):
                self.callbacks['activity_completed'](results)
                
            return results
            
        except Exception as e:
            logger.exception(_("Failed to complete activity: {0}").format(str(e)))
            if self.callbacks.get('error_occurred'):
                self.callbacks['error_occurred'](str(e))
            raise
            
    def handle_user_action(self, action: UserAction) -> None:
        """Handle user actions like pause, resume, skip"""
        try:
            if not self.learning_engine:
                raise Exception("Session not started")
                
            self.learning_engine.handle_user_action(action)
            self.state.update_action(action)
                
        except Exception as e:
            logger.exception(_("Failed to handle user action {0}: {1}").format(action, str(e)))
            if self.callbacks.get('error_occurred'):
                self.callbacks['error_occurred'](str(e))
            raise
            
    def add_media_listener(self, listener) -> bool:
        """Forward this session's media generation events to *listener*.

        Called on the generation worker's thread, so a UI consumer has to
        marshal onto its own. Returns whether there was an engine to attach to.
        """
        if not self.learning_engine:
            return False
        self.learning_engine.media.add_listener(listener)
        return True

    def get_session_progress(self) -> Dict[str, Any]:
        """Get the current progress of the session"""
        return {
            'state': self.state.get_progress(),
            'current_activity': self.state.current_activity
        }
        
    def cleanup(self) -> None:
        """Clean up session resources"""
        if self.learning_engine:
            self.learning_engine.cleanup()
        self.learning_engine = None 