"""MinniCode's own model calls. The key is saved locally on the user's disk and Minni never
sees it. The user's NVIDIA and OpenRouter keys go from their disk
straight to those two providers; Minni's backend is not in the model path for an
installed MinniCode. Ported from minniai.com's LLMService (registry.coding_plan, the
OpenAI-compatible streaming, the repetition check) so behaviour matches.
"""
