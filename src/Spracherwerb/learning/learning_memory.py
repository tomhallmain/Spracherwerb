from dataclasses import dataclass
import gc
import json
import os
from typing import Optional, Dict, List, Any

from lib.cache_paths import resolve_cache_file
from lib.logging_setup import get_logger
from .learning_spot_profile import LearningSpot, LearningSpotProfile
from lib.translations import _

logger = get_logger(__name__)


def _memory_file() -> str:
    return resolve_cache_file('learning_memory.json')


# The parts kept between runs, with the type of each language's entry.
_SAVED = {
    'vocabulary_learned': list,
    'grammar_points_covered': list,
    'activity_progress': dict,
}


def _checked_progress(data) -> Dict[str, Dict[str, Any]]:
    """The saved parts of *data*, an absent one empty. ValueError if one has
    the wrong shape."""
    if not isinstance(data, dict):
        raise ValueError(_("unexpected file contents"))
    progress = {name: data.get(name, {}) for name in _SAVED}
    for name, entry_type in _SAVED.items():
        by_language = progress[name]
        if not isinstance(by_language, dict) or not all(
                isinstance(entry, entry_type) for entry in by_language.values()):
            raise ValueError(_("unexpected value for {0}").format(name))
    return progress


def _set_aside(path: str) -> bool:
    """Rename a damaged file, so a new one can be written."""
    aside = f"{path}.unreadable"
    try:
        os.replace(path, aside)
    except OSError as e:
        logger.error(_("Could not move {0} to {1}: {2}").format(path, aside, e))
        return False
    logger.warning(_("Moved {0} to {1}").format(path, aside))
    return True


@dataclass
class LearningSpotSnapshot:
    """A memory-efficient snapshot of a learning spot's essential data."""
    creation_time: float
    content: str
    was_spoken: bool
    interaction_type: str
    requires_response: bool
    media_generated: bool
    activity_type: str

    @classmethod
    def from_learning_spot(cls, spot: LearningSpot, activity_type: str) -> 'LearningSpotSnapshot':
        """Create a snapshot from a full learning spot."""
        return cls(
            creation_time=spot.timestamp,
            content=spot.content,
            was_spoken=spot.was_spoken,
            interaction_type=spot.interaction_type,
            requires_response=spot.requires_response,
            media_generated=spot.media_generated,
            activity_type=activity_type
        )


class LearningMemory:
    """Manages cross-session learning data and history."""
    
    # Class-level storage
    all_learning_spots: List[LearningSpot] = []
    current_session_spots: List[LearningSpot] = []
    max_memory_size = 1000
    max_historical_snapshots = 5000
    _historical_snapshots: Dict[float, LearningSpotSnapshot] = {}  # Keyed by creation_time
    
    # Learning progress tracking
    vocabulary_learned: Dict[str, List[str]] = {}  # language -> list of words
    grammar_points_covered: Dict[str, List[str]] = {}  # language -> list of points
    activity_progress: Dict[str, Dict[str, int]] = {}  # language -> activity_type -> count
    session_history: List[Dict[str, Any]] = []  # List of completed sessions
    
    # False when the saved progress could not be read and is still in place, so
    # that saving does not overwrite it.
    _can_save = True

    @staticmethod
    def load():
        """Replace the progress in memory with the saved one. Call this before
        an activity starts: the first save overwrites the file."""
        path = _memory_file()
        LearningMemory._can_save = True
        try:
            with open(path, 'r', encoding='utf-8') as f:
                progress = _checked_progress(json.load(f))
        except FileNotFoundError:
            progress = _checked_progress({})
        except (OSError, ValueError) as e:
            logger.error(_("Error loading learning memory: {0}").format(e))
            progress = _checked_progress({})
            # An OSError can be temporary, such as a locked file; the contents
            # may be fine, so the file stays where it is.
            LearningMemory._can_save = isinstance(e, ValueError) and _set_aside(path)
            if not LearningMemory._can_save:
                logger.warning(_("Learning progress will not be saved until the app is restarted."))
        for name, value in progress.items():
            setattr(LearningMemory, name, value)
        logger.debug("Learning progress loaded: words=%d, grammar points=%d",
                     sum(map(len, LearningMemory.vocabulary_learned.values())),
                     sum(map(len, LearningMemory.grammar_points_covered.values())))

    @staticmethod
    def save():
        """Write the progress to disk, through a temporary file so that an
        interrupted write leaves the previous one intact."""
        if not LearningMemory._can_save:
            return
        path = _memory_file()
        tmp_path = f"{path}.tmp"
        try:
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump({name: getattr(LearningMemory, name) for name in _SAVED}, f,
                          ensure_ascii=False, indent=2)
            os.replace(tmp_path, path)
        except (OSError, TypeError, ValueError) as e:
            logger.error(_("Error saving learning memory: {0}").format(e))

    @staticmethod
    def update_all_learning_spots(spot: LearningSpot, activity_type: str):
        """Update the learning spots list and maintain historical snapshots."""
        logger.debug(f"Updating all learning spots: current count={len(LearningMemory.all_learning_spots)}, new spot creation_time={spot.timestamp}")
        
        if len(LearningMemory.all_learning_spots) > 0:
            # Clean up the previous spot if it exists
            previous_spot = LearningMemory.all_learning_spots[0]
            logger.debug(f"Cleaning up previous spot: creation_time={previous_spot.timestamp}, was_spoken={previous_spot.was_spoken}")
            gc.collect()

        # Add to current spots
        LearningMemory.all_learning_spots.insert(0, spot)
        
        if len(LearningMemory.all_learning_spots) > LearningMemory.max_memory_size:
            logger.debug(f"Exceeding max memory size ({LearningMemory.max_memory_size}), converting excess spots to snapshots")
            for spot in LearningMemory.all_learning_spots[LearningMemory.max_memory_size:]:
                LearningMemory._add_historical_snapshot(spot, activity_type)
            LearningMemory.all_learning_spots = LearningMemory.all_learning_spots[:LearningMemory.max_memory_size]

    @staticmethod
    def _add_historical_snapshot(spot: LearningSpot, activity_type: str):
        """Add a learning spot snapshot to historical storage."""
        snapshot = LearningSpotSnapshot.from_learning_spot(spot, activity_type)
        LearningMemory._historical_snapshots[spot.timestamp] = snapshot
        
        # Purge old snapshots if we exceed the limit
        if len(LearningMemory._historical_snapshots) > LearningMemory.max_historical_snapshots:
            oldest_times = sorted(LearningMemory._historical_snapshots.keys())[:-LearningMemory.max_historical_snapshots]
            for time_key in oldest_times:
                del LearningMemory._historical_snapshots[time_key]

    @staticmethod
    def update_current_session_spots(spot: LearningSpot):
        """Update the current session's learning spots."""
        LearningMemory.current_session_spots.insert(0, spot)
        if len(LearningMemory.current_session_spots) > LearningMemory.max_memory_size:
            LearningMemory.current_session_spots = LearningMemory.current_session_spots[:LearningMemory.max_memory_size]

    @staticmethod
    def get_previous_session_spot(idx: int = 0, creation_time: Optional[float] = None) -> Optional[LearningSpot]:
        """Get the previous learning spot at the given index."""
        logger.debug(f"get_previous_session_spot called: idx={idx}, creation_time={creation_time}, list_length={len(LearningMemory.current_session_spots)}")
        
        if len(LearningMemory.current_session_spots) <= idx:
            return None
            
        if creation_time is None:
            return LearningMemory.current_session_spots[idx]
            
        base_idx = idx
        while base_idx < len(LearningMemory.current_session_spots):
            spot = LearningMemory.current_session_spots[base_idx]
            if spot.timestamp < creation_time:
                break
            base_idx += 1
            
        if base_idx >= len(LearningMemory.current_session_spots):
            return None
            
        target_idx = base_idx + idx
        if target_idx >= len(LearningMemory.current_session_spots):
            return None

        return LearningMemory.current_session_spots[target_idx]

    @staticmethod
    def update_vocabulary(language: str, word: str):
        """Add a word to the learned vocabulary of a language and save it."""
        if language not in LearningMemory.vocabulary_learned:
            LearningMemory.vocabulary_learned[language] = []
        if word not in LearningMemory.vocabulary_learned[language]:
            LearningMemory.vocabulary_learned[language].append(word)
            LearningMemory.save()

    @staticmethod
    def update_grammar(language: str, grammar_point: str):
        """Add a covered grammar point for a language and save it."""
        if language not in LearningMemory.grammar_points_covered:
            LearningMemory.grammar_points_covered[language] = []
        if grammar_point not in LearningMemory.grammar_points_covered[language]:
            LearningMemory.grammar_points_covered[language].append(grammar_point)
            LearningMemory.save()

    @staticmethod
    def update_activity_progress(language: str, activity_type: str):
        """Update the progress for a specific activity type in a language."""
        if language not in LearningMemory.activity_progress:
            LearningMemory.activity_progress[language] = {}
        if activity_type not in LearningMemory.activity_progress[language]:
            LearningMemory.activity_progress[language][activity_type] = 0
        LearningMemory.activity_progress[language][activity_type] += 1

    @staticmethod
    def add_session_to_history(session_data: Dict[str, Any]):
        """Add a completed session to the history."""
        LearningMemory.session_history.append(session_data)
        if len(LearningMemory.session_history) > 100:  # Keep last 100 sessions
            LearningMemory.session_history = LearningMemory.session_history[-100:]
