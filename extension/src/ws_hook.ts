/**
 * Strictly read-only MAIN-world WebSocket observer entry point for Colonist.io.
 */
import { type HookWindowLike, installReadOnlyHook } from "./ws_hook_core.ts";

installReadOnlyHook(window as unknown as HookWindowLike);
