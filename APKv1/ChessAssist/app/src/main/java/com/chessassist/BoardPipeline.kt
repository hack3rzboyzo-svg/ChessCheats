package com.chessassist

import android.graphics.Bitmap
import android.graphics.RectF

/**
 * Per-frame entry point. Right now it only proves capture + overlay work: it draws a demo
 * frame pair once. Next steps replace this with: find board -> track game -> Stockfish -> show move.
 */
object BoardPipeline {
    private var shown = false

    fun reset() { shown = false }

    fun process(frame: Bitmap, overlay: OverlayView) {
        if (shown) return
        shown = true
        val s = frame.width / 8f
        overlay.show(
            RectF(s * 3, s * 5, s * 4, s * 6),
            RectF(s * 3, s * 3, s * 4, s * 4),
            "Capture OK ${frame.width}x${frame.height}")
    }
}
