from datetime import datetime

from sqlalchemy import (
    Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint,
)

from database import Base





class User(Base):
  __tablename__ = "users"

  id = Column(Integer, primary_key=True, index=True)
  email = Column(String(255), unique=True, index=True, nullable=False)
  password_hash = Column(String(255), nullable=False)
  name = Column(String(100), nullable=True)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ExamAttempt(Base):
  __tablename__ = "exam_attempts"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  score = Column(Integer, nullable=False)
  accuracy = Column(Float, nullable=False)
  completion_time = Column(Integer, nullable=False)
  error_types = Column(Text, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ListeningAttempt(Base):
  __tablename__ = "listening_attempts"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  score = Column(Integer, nullable=False)
  total = Column(Integer, nullable=False)
  accuracy = Column(Float, nullable=False)
  completion_time = Column(Integer, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class WritingSession(Base):
  __tablename__ = "writing_sessions"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  session_id = Column(String(64), unique=True, index=True, nullable=False)
  mode = Column(String(20), nullable=False)
  task1_prompt = Column(Text, nullable=True)
  task2_prompt = Column(Text, nullable=True)
  task1_steps = Column(Text, nullable=True)
  task2_steps = Column(Text, nullable=True)
  task1_text = Column(Text, nullable=True)
  task2_text = Column(Text, nullable=True)
  task1_evaluation = Column(Text, nullable=True)
  task2_evaluation = Column(Text, nullable=True)
  is_submitted = Column(Boolean, default=False, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
  updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class TcfWritingSession(Base):
  __tablename__ = "tcf_writing_sessions"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  session_id = Column(String(64), unique=True, index=True, nullable=False)
  mode = Column(String(20), nullable=False)
  task1_prompt = Column(Text, nullable=True)
  task2_prompt = Column(Text, nullable=True)
  task3_prompt = Column(Text, nullable=True)
  task1_steps = Column(Text, nullable=True)
  task2_steps = Column(Text, nullable=True)
  task3_steps = Column(Text, nullable=True)
  task1_text = Column(Text, nullable=True)
  task2_text = Column(Text, nullable=True)
  task3_text = Column(Text, nullable=True)
  task1_evaluation = Column(Text, nullable=True)
  task2_evaluation = Column(Text, nullable=True)
  task3_evaluation = Column(Text, nullable=True)
  is_submitted = Column(Boolean, default=False, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
  updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class LearnSession(Base):
  __tablename__ = "learn_sessions"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  source_type = Column(String(20), nullable=False)  # text, pdf, image, chat
  topic = Column(String(200), nullable=True)
  level = Column(String(10), nullable=True)
  score = Column(Float, nullable=True)
  grammar = Column(Float, nullable=True)
  vocabulary = Column(Float, nullable=True)
  structure = Column(Float, nullable=True)
  exercises_total = Column(Integer, default=0, nullable=False)
  exercises_completed = Column(Integer, default=0, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class SpeakingSession(Base):
  """Stores speaking test session with conversation context and audio responses."""
  __tablename__ = "speaking_sessions"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  session_id = Column(String(64), unique=True, index=True, nullable=False)
  task_type = Column(String(20), nullable=False)  # basic_interaction, role_play, opinion
  topic = Column(String(255), nullable=True)
  conversation_context = Column(Text, nullable=True)  # JSON: [{role, text, audio_url?, timestamp}...]
  exchange_count = Column(Integer, default=0, nullable=False)  # Track max 5 exchanges
  overall_score = Column(Float, nullable=True)
  transcription_accuracy = Column(Float, nullable=True)
  grammar_score = Column(Float, nullable=True)
  relevance_score = Column(Float, nullable=True)
  length_score = Column(Float, nullable=True)
  is_completed = Column(Boolean, default=False, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
  updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class UserAudioResponse(Base):
  """Stores individual user audio responses during speaking tests."""
  __tablename__ = "user_audio_responses"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  speaking_session_id = Column(Integer, ForeignKey("speaking_sessions.id"), index=True, nullable=False)
  exchange_number = Column(Integer, nullable=False)  # 1st, 2nd, 3rd response, etc.
  audio_url = Column(String(500), nullable=True)  # Path to stored audio blob
  transcript = Column(Text, nullable=True)  # User's transcribed response
  response_score = Column(Float, nullable=True)  # Score for this specific response
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class QuestionValidation(Base):
  """Tracks question generation validation (ensures answer grounded in text/audio)."""
  __tablename__ = "question_validations"

  id = Column(Integer, primary_key=True, index=True)
  question_id = Column(String(100), nullable=False, index=True)  # question_number-session_id
  module = Column(String(20), nullable=False)  # reading, listening
  source_text_span = Column(Text, nullable=True)  # The actual text supporting the question
  correct_answer_span = Column(Text, nullable=True)  # The specific text proving the answer
  is_valid = Column(Boolean, default=True, nullable=False)
  validation_score = Column(Float, nullable=True)  # Confidence 0-1
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class PronunciationEvaluation(Base):
  """Stores pronunciation evaluation results for individual practice sessions."""
  __tablename__ = "pronunciation_evaluations"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  target_text = Column(String(500), nullable=False)  # Expected text
  user_text = Column(Text, nullable=True)  # What user actually said
  accuracy = Column(Float, nullable=False)  # 0-10 score
  clarity = Column(Float, nullable=False)  # 0-10 score
  mistakes = Column(Text, nullable=True)  # JSON list of mistakes
  feedback = Column(Text, nullable=True)  # Evaluator feedback
  improved_version = Column(Text, nullable=True)  # Correction guide
  audio_url = Column(String(500), nullable=True)  # URL to user's audio
  language = Column(String(5), default="fr", nullable=False)  # fr, en
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class VocabularyWord(Base):
  """Stores vocabulary words and user's learning progress."""
  __tablename__ = "vocabulary_words"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  word = Column(String(255), nullable=False, index=True)
  language = Column(String(5), default="fr", nullable=False)  # fr, en
  level = Column(String(5), nullable=False)  # A1, A2, B1, B2, C1, C2
  meaning = Column(Text, nullable=False)
  example = Column(Text, nullable=False)
  example_translation = Column(Text, nullable=True)
  phonetic = Column(String(500), nullable=True)  # Pronunciation guide
  audio_url = Column(String(500), nullable=True)  # URL to ElevenLabs audio
  is_learned = Column(Boolean, default=False, nullable=False)
  practice_count = Column(Integer, default=0, nullable=False)
  last_practiced = Column(DateTime, nullable=True)
  correct_count = Column(Integer, default=0, nullable=False)  # Correct pronunciations
  accuracy_score = Column(Float, nullable=True)  # Average accuracy
  source = Column(String(50), nullable=True)  # generated, imported, etc.
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
  updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class TtsAudioHistory(Base):
  """Stores TTS-generated audio files per user for the inventory feature."""
  __tablename__ = "tts_audio_history"

  id = Column(Integer, primary_key=True, index=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=True)
  audio_url = Column(String(500), nullable=False)
  voice_id = Column(String(50), nullable=False)
  voice_label = Column(String(100), nullable=False)
  text_preview = Column(String(200), nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class TtsJob(Base):
  """A text-to-speech job. Kept in the database so a server restart cannot make a running job vanish."""
  __tablename__ = "tts_jobs"

  id = Column(String(40), primary_key=True)
  status = Column(String(12), nullable=False, default="pending")
  audio_url = Column(String(500), nullable=True)
  error = Column(String(300), nullable=True)
  total_parts = Column(Integer, nullable=False, default=1)
  done_parts = Column(Integer, nullable=False, default=0)
  chars = Column(Integer, nullable=False, default=0)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
  updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class McpToken(Base):
  """
  A token an AI agent (Grok) uses to call the MCP server (/mcp) as this user. The token itself is shown once
  at creation; only its SHA-256 is stored (see mcp_tokens.py).
  """
  __tablename__ = "mcp_tokens"

  id = Column(String(16), primary_key=True)
  user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
  name = Column(String(80), nullable=False)
  hint = Column(String(40), nullable=False)
  token_hash = Column(String(64), unique=True, index=True, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
  last_used_at = Column(DateTime, nullable=True)
  revoked_at = Column(DateTime, nullable=True)


class SeenItem(Base):
  """One practice item a learner has already been served. No expiry and no cap."""
  __tablename__ = "seen_items"
  __table_args__ = (
    UniqueConstraint("learner_key", "module", "fingerprint", name="uq_seen_learner_item"),
    Index("ix_seen_learner_module", "learner_key", "module"),
  )

  id = Column(Integer, primary_key=True)
  learner_key = Column(String(80), nullable=False)
  module = Column(String(40), nullable=False)
  fingerprint = Column(String(64), nullable=False)
  simhash = Column(String(16), nullable=True)
  label = Column(String(240), nullable=True)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ContentRegistry(Base):
  """Every text ever generated, so a restarted pool does not recreate a known item."""
  __tablename__ = "content_registry"

  fingerprint = Column(String(64), primary_key=True)
  module = Column(String(40), nullable=False, index=True)
  simhash = Column(String(16), nullable=True)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class PregenItem(Base):
  """A ready-to-serve item. claimed_at is set by the worker that hands it out."""
  __tablename__ = "pregen_items"
  __table_args__ = (
    Index("ix_pregen_unclaimed", "pool", "pool_key", "claimed_at"),
    UniqueConstraint("pool", "fingerprint", name="uq_pregen_fingerprint"),
  )

  id = Column(Integer, primary_key=True)
  pool = Column(String(40), nullable=False)
  pool_key = Column(String(120), nullable=False)
  fingerprint = Column(String(64), nullable=False, index=True)
  simhash = Column(String(16), nullable=True)
  payload = Column(Text, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
  claimed_at = Column(DateTime, nullable=True)
  claim_token = Column(String(40), nullable=True)


class ExamSlot(Base):
  """The question a learner already received for one exam slot, so a resume shows the same item."""
  __tablename__ = "exam_slots"
  __table_args__ = (
    UniqueConstraint("learner_key", "exam_session_id", "module", "slot", name="uq_exam_slot"),
  )

  id = Column(Integer, primary_key=True)
  learner_key = Column(String(80), nullable=False)
  exam_session_id = Column(String(80), nullable=False)
  module = Column(String(40), nullable=False)
  slot = Column(String(40), nullable=False)
  fingerprint = Column(String(64), nullable=False)
  payload = Column(Text, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class StoredAudioChunk(Base):
  """One 1 MB piece of a large recording. Pieces are written one at a time, so saving never holds the whole file."""
  __tablename__ = "stored_audio_chunks"

  name = Column(String(200), primary_key=True)
  idx = Column(Integer, primary_key=True)
  total = Column(Integer, nullable=False)
  mime = Column(String(40), nullable=False, default="audio/mpeg")
  content = Column(LargeBinary, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class StoredAudio(Base):
  """MP3/WAV bytes so a restart or a second instance can still serve the URL."""
  __tablename__ = "stored_audio"

  name = Column(String(200), primary_key=True)
  # TEXT, not VARCHAR(64). A descriptive key is longer than 64 characters; Postgres
  # rejects the insert and the whole audio request used to fail. The store also hashes
  # long keys, and startup widens any column that was created as VARCHAR(64).
  script_key = Column(Text, nullable=True, index=True)
  mime = Column(String(40), nullable=False, default="audio/mpeg")
  content = Column(LargeBinary, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class WritingEvalCache(Base):
  """Same task, prompt and response always return the first score, even after a restart."""
  __tablename__ = "writing_eval_cache"

  cache_key = Column(String(64), primary_key=True)
  raw_text = Column(Text, nullable=False)
  result_json = Column(Text, nullable=False)
  created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
