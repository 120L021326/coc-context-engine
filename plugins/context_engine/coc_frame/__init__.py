"""Hermes discovery entry point for the CoC context-frame engine."""

from .engine import CocFrameEngine


def register(ctx):
    ctx.register_context_engine(CocFrameEngine())


__all__ = ["CocFrameEngine", "register"]

