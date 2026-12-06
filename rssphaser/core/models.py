"""Core models (added in M2).

The module exists now because Django sends post_migrate only for apps with a models module,
and CoreConfig relies on that signal to create the cache table.
"""
