from typing import Optional, Dict, Any, List
import time

from extensions.gutenberg import Gutenberg
from extensions.languagetool import LanguageTool
from Spracherwerb.llm.llm_adapter import LLM
from extensions.teikr_client import TeikrClient
from extensions.wordreference import WordReference
from Spracherwerb.config import config
from lib.logging_setup import get_logger
from lib.translations import _

from .activity_registry import ActivityRegistry
from .activity_results import ModuleServices
from .activity_types import ActivityType
from .media_generation import MediaGenerationService
from .vocabulary_pool import VocabularyPool
from .voice import Voice
from .prompter import Prompter
from .session_context import SessionContext, UserAction
from .session_config import SessionConfig

logger = get_logger(__name__)


def _text_to_speak(result) -> str:
    return result.text_response if result.voice_text is None else result.voice_text


def _teikr_client_from_config() -> TeikrClient:
    return TeikrClient(
        config.server_host,
        config.server_port,
        config.server_password,
        client_id=config.teikr_client_id,
        debug=config.debug,
    )


class LearningEngine:
    """Routes learning activities to registered module implementations."""

    def __init__(
        self,
        session_config: SessionConfig,
        session_state: SessionContext,
        registry: ActivityRegistry | None = None,
        vocabulary_pool: VocabularyPool | None = None,
    ):
        self.config = session_config
        self.state = session_state
        self.registry = registry or ActivityRegistry
        self.vocabulary_pool = vocabulary_pool or VocabularyPool()
        self.voice = Voice()
        self.prompter = Prompter()
        self.teikr_client = _teikr_client_from_config()
        # Owns the generation worker for this session. Modules hand it requests
        # rather than calling teikr_client directly, so a slow picture holds up at
        # most the item being asked about.
        self.media = MediaGenerationService(teikr_client=self.teikr_client)
        self.llm = LLM.from_config()
        self.word_reference = WordReference()
        self.language_tool = LanguageTool(api_key=config.api_keys.get("languagetool"))
        self.gutenberg = Gutenberg()
        self.current_activity: Optional[str] = None
        self.current_module = None
        self.activity_results: Dict[str, Any] = {}
        self._setup_voice()

    def _setup_voice(self) -> None:
        self.voice.set_language(self.config.target_language)
        self.voice.set_speed(1.0)

    def _services(self) -> ModuleServices:
        return ModuleServices(
            prompter=self.prompter,
            voice=self.voice,
            session_config=self.config,
            session_context=self.state,
            vocabulary_pool=self.vocabulary_pool,
            teikr_client=self.teikr_client,
            media=self.media,
            llm=self.llm,
            word_reference=self.word_reference,
            language_tool=self.language_tool,
            gutenberg=self.gutenberg,
        )

    def _maybe_generate_voice(self, text: str) -> Optional[str]:
        if not text or not self.config.enable_pronunciation_practice:
            return None
        return self.voice.generate_speech(text, topic=self.current_activity or "learning")

    def start_activity(self, activity_type: str) -> Dict[str, Any]:
        if not self.state.is_active():
            raise Exception("Cannot start activity in inactive session")

        resolved_type = ActivityType.from_value(activity_type)
        module = self.registry.create(resolved_type)
        services = self._services()

        self.current_activity = activity_type
        self.current_module = module
        self.state.set_current_activity(activity_type)
        self.activity_results = {
            "start_time": time.time(),
            "activity_type": activity_type,
            "responses": [],
            "media_generated": [],
        }

        started = time.monotonic()
        start_result = module.start(services)
        if start_result.voice_response is None:
            start_result.voice_response = self._maybe_generate_voice(_text_to_speak(start_result))

        payload = start_result.to_dict()
        payload["config"] = self.config.to_dict()
        logger.info(_("Activity started: {0} ({1} to {2}, level: {3})").format(
            activity_type, self.config.source_language, self.config.target_language,
            self.config.proficiency_level))
        logger.debug(f"{activity_type} took {time.monotonic() - started:.1f}s to start, "
                     f"expects_response={start_result.expects_response}")
        return payload

    def process_user_response(self, response: str) -> Dict[str, Any]:
        if not self.current_activity or self.current_module is None:
            raise Exception("No active activity to process response for")

        services = self._services()
        started = time.monotonic()
        turn_result = self.current_module.handle_response(response, services)
        if turn_result.voice_response is None:
            turn_result.voice_response = self._maybe_generate_voice(_text_to_speak(turn_result))

        self.activity_results["responses"].append(
            {
                "user_input": response,
                "system_response": turn_result.text_response,
                "timestamp": time.time(),
                "is_complete": turn_result.is_complete,
            }
        )
        if turn_result.media_path:
            self.activity_results["media_generated"].append(turn_result.media_path)
        logger.debug(f"{self.current_activity} turn {len(self.activity_results['responses'])} "
                     f"took {time.monotonic() - started:.1f}s, is_complete={turn_result.is_complete}")

        return turn_result.to_dict()

    def generate_media(self, content: str) -> Optional[str]:
        if not self.config.enable_visual_learning:
            return None
        # Media generation will be centralized in a dedicated service (Phase 4 modules).
        return None

    def complete_activity(self) -> Dict[str, Any]:
        if not self.current_activity or self.current_module is None:
            raise Exception("No active activity to complete")

        services = self._services()
        module_results = self.current_module.complete(services)
        self.activity_results["module_results"] = module_results
        for key, value in module_results.items():
            if key not in self.activity_results:
                self.activity_results[key] = value

        self.activity_results["end_time"] = time.time()
        self.activity_results["duration"] = (
            self.activity_results["end_time"] - self.activity_results["start_time"]
        )

        self.state.complete_activity(self.current_activity, self.activity_results)
        logger.info(_("Activity ended: {0} (answers: {1}, minutes: {2:.1f})").format(
            self.current_activity, len(self.activity_results["responses"]),
            self.activity_results["duration"] / 60))

        self.current_activity = None
        self.current_module = None
        results = self.activity_results.copy()
        self.activity_results = {}
        return results

    def handle_user_action(self, action: UserAction) -> None:
        self.state.update_action(action)

        if action == UserAction.PAUSE:
            self.voice.pause()
        elif action == UserAction.RESUME:
            self.voice.resume()
        elif action == UserAction.SKIP_ACTIVITY:
            self.complete_activity()

    def cleanup(self) -> None:
        self.voice.cleanup()
        self.media.shutdown()
        self.current_activity = None
        self.current_module = None
        self.activity_results = {}
