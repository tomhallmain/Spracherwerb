# Spracherwerb

Spracherwerb is an interactive language learning application that combines the power of large language models with text-to-speech technology and AI-generated imagery to create an immersive language learning experience. The application provides personalized language lessons, practice exercises, and real-time feedback through an intuitive interface, enhanced by visual learning aids.

NOTE: This project is a work in progress, and the features listed below may not be available at this time, as this is README is currently used as a planning document.

## Installation steps

- Download Coqui-TTS source from https://github.com/coqui-ai/TTS
- Install Coqui-TTS using `pip install -e.`
- Set `coqui_tts_location` in config.json (see Configuration) to the path of Coqui-TTS source.
- Set up an LLM server. The default is Ollama: install it following the instructions at https://github.com/ollama/ollama, pull a model, and ensure it is serving with `ollama serve`. Other servers can be used through `llm_backend` below.
- In a virtual environment, run `pip install -r requirements.txt` on this directory.

## Configuration

Most settings can be changed in the app with the "Settings" button in the left panel, which writes them to `config.json`. The rest are edited in that file.

Your files are kept outside this directory, in `%APPDATA%\spracherwerb` on Windows and `~/.local/share/spracherwerb` elsewhere:

- `configs/` - `config.json` and Piper voices
- `cache/` - the encrypted application cache (which holds your blacklist), downloaded dictionary and book data, generated images and speech
- `logs/`

Saved translations are in the per-user cache directory of your operating system, with an optional copy in `backup_dir`. Files that earlier versions kept in this directory are moved when the application starts; a file already present in the new location is never overwritten, and the log names each one that was left. If there is no `config.json`, the settings of `src/Spracherwerb/data/config_example.json` apply until you save your own. Set `SPRACHERWERB_APP_DATA_DIR` to use another location; existing files are not moved while it is set.

- Set `LANGUAGE` environment variable to your target language code. If not supported, the language will default to English.
    - NOTE: Currently, Coqui-TTS has limited support for non-Roman characters. Support for additional writing systems will be added as better open-source TTS solutions become available.
- `muse_config`
    - `muse_language_learning_language` - Set your target language for learning
    - `muse_language_learning_language_level` - Set your current proficiency level (beginner, intermediate, advanced)
- `llm_backend` - The kind of LLM server: `ollama` (default), `openai_compatible` (Basalt, llama.cpp, LM Studio, vLLM or a hosted API) or `anthropic`.
- `llm_base_url` - The server's address. Empty uses the backend's default, for Ollama `http://127.0.0.1:11434`.
- `llm_api_key` - Only hosted APIs need one. A key entered here is moved into encrypted storage the first time it is used. Lesson prompts and your answers are sent to the server, and hosted APIs usually charge per request; `llm_daily_request_limit` caps the requests per day (0 = no limit).
- `llm_model_name` - The name of the LLM to use, exactly as the server lists it. Empty uses the first model listed; hosted APIs need a name.
- `llm_timeout_seconds` - The longest a response may take (default: 180). Models that reason before answering (DeepSeek-R1, Qwen3, QwQ) get at least 300. Raise it for slower hardware.
- `llm_max_concurrent_requests` - Requests sent to the server at once (default: 1).
- `llm_context_length`, `llm_keep_alive` - Ollama only: context size in tokens (0 = the model's default) and how long the model stays loaded, e.g. `10m`.
- `llm_use_streaming` - Receive responses piece by piece rather than all at once.
- `llm_stream_redundancy`, `llm_thinking_budget_chars` - Stop repetitive or stalled output early (implies streaming). The budget limits the characters a model may spend reasoning before its answer (default: 8000).
- `llm_track_prompts_and_responses` - Write prompts and responses, including your answers, to a JSON file in `cache/llm` of the application data directory.
- `text_cleaner_ruleset` - Add rules to this list to edit text before it is spoken by the application
- `prompts_directory` - Your own directory of prompts for different topics and languages. Empty uses the ones shipped in `src/Spracherwerb/data/prompts`. Supports:
  - System prompts in root directory
  - Language-specific prompts in subdirectories (e.g., 'en/', 'de/')
  - Automatic translation fallback when language-specific prompts aren't available

The application cache is encrypted, and the keys for it are backed up
automatically to an external drive (set `SPRACHERWERB_KEY_BACKUP_DIR` to choose
where). Run `python scripts/key_material.py` to check that backup's state, or
`python scripts/key_material.py backup` to take one by hand.

## Blacklist

Text from the LLM, and the Gutenberg excerpts used for reading comprehension, are checked against a list of words and phrases. Your translations and dictionary results are not. Matches are only written to the log unless you choose otherwise with the "Blacklist" button in the left panel. An LLM response that matches is then asked for again, up to three times, and dropped if none passes; for an excerpt the next book is tried. What is already in the prompt or the conversation never counts as a match in an LLM response. The same window lets you edit, import, export and test the list.

A default list applies until you change it; from then on the list is your own. The default entries are English and check only passages recognised as English, so they do not match harmless words of the language you are learning, such as German "dick". Entries you add or import check every language unless they are marked as English only. To make your list the shipped default, run `python scripts/update_default_blacklist.py`.

## Features

- Interactive language lessons with real-time feedback
- Text-to-speech pronunciation assistance
- AI-generated visual learning aids
- Customizable learning paths based on proficiency level
- Vocabulary building exercises with visual associations
- Grammar practice sessions
- Cultural context and usage examples
- Progress tracking
- Conversation practice with the AI tutor
- Writing exercises with corrections
- Listening comprehension exercises
- Visual vocabulary builder with AI-generated images
- Multi-language image generation support
- Save translations with notes

## Visual Learning

The application integrates with AI image generation software to create visual learning aids:
- Automatic generation of images for vocabulary words
- Visual context for cultural concepts
- Scene generation for situational dialogues
- Multi-language support in image generation
- Real-time image display in the learning interface
- Customizable image generation parameters
- Visual memory aids for language concepts

## Usage

- In your virtual environment, run `python app.py` to start the application
- Select your target language and proficiency level
- Choose from various learning activities:
  - Vocabulary drills with visual aids
  - Grammar exercises
  - Conversation practice
  - Listening comprehension
  - Writing exercises
  - Cultural lessons with visual context
  - Visual vocabulary builder

## Testing

- Run the test suite with `pytest`. Tests marked `network` are deselected, so a
  default run needs no internet connection and no API keys.
- The `network` tests hit live external APIs (Gutenberg, Forvo, LibriVox,
  Tatoeba, Wiktionary, …) and an LLM server. They are slow, some need API
  keys, and they fail on the service's bad day rather than on a change of
  yours, so run them deliberately:
  ```bash
  pytest -m network
  ```
- To run everything, network tests included:
  ```bash
  pytest -m ""
  ```

## Learning Activities

The application offers various learning activities through the prompts in `src/Spracherwerb/data/prompts/activities`:

- `vocabulary_builder` - Focused vocabulary learning with context, usage examples, and AI-generated images
- `grammar_practice` - Interactive grammar exercises with explanations
- `conceptual_learning` - Broad rules that apply across the language, with examples (drawing on saved translations) and multiple-choice questions
- `conversation_practice` - Simulated conversations with the AI tutor
- `listening_comprehension` - Audio-based exercises with follow-up questions
- `writing_practice` - Writing exercises with AI feedback
- `cultural_context` - Cultural insights and real-world language usage with visual aids
- `pronunciation_guide` - Detailed pronunciation assistance
- `idioms_and_expressions` - Learning common phrases and idioms with visual context
- `reading_comprehension` - Text-based exercises with comprehension questions
- `situational_dialogues` - Practice conversations for specific situations with scene visualization
- `visual_vocabulary` - Interactive vocabulary learning with AI-generated images

## Customization

The application can be customized to focus on specific aspects of language learning:
- Adjust difficulty levels
- Focus on particular language skills
- Customize learning pace
- Set specific learning goals
- Choose preferred learning methods
- Select topics of interest
- Configure image generation parameters
- Adjust visual learning preferences

## Note on Speech Recognition

While the application currently supports text-based input for exercises and practice, future versions will integrate speech recognition capabilities for pronunciation practice and speaking exercises. This will be implemented once reliable open-source speech recognition solutions become available for a wider range of languages.






