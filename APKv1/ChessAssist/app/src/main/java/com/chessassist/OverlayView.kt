package com.chessassist

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.RectF
import android.view.View
import android.view.WindowManager
import android.graphics.Paint

/** Click-through overlay: blue frame = move FROM, green frame = move TO, plus a text label. */
class OverlayView(ctx: Context) : View(ctx) {
    @Volatile private var from: RectF? = null
    @Volatile private var to: RectF? = null
    @Volatile private var label: String = ""

    private val d = resources.displayMetrics.density
    private val blue = Paint().apply {
        style = Paint.Style.STROKE; color = Color.rgb(0, 170, 255); strokeWidth = 3 * d; isAntiAlias = true
    }
    private val green = Paint().apply {
        style = Paint.Style.STROKE; color = Color.rgb(0, 235, 110); strokeWidth = 3 * d; isAntiAlias = true
    }
    private val pill = Paint().apply { color = Color.argb(210, 20, 20, 20); isAntiAlias = true }
    private val text = Paint().apply {
        color = Color.WHITE; textSize = 16 * d; isFakeBoldText = true; isAntiAlias = true
    }

    /** Safe to call from any thread. Rects are in screen pixels. */
    fun show(from: RectF?, to: RectF?, label: String) {
        this.from = from; this.to = to; this.label = label
        postInvalidate()
    }

    fun clear() = show(null, null, "")

    override fun onDraw(c: Canvas) {
        from?.let { c.drawRect(inset(it), blue) }
        to?.let { c.drawRect(inset(it), green) }
        val l = label
        if (l.isNotEmpty()) {
            val w = text.measureText(l) + 24 * d
            val top = 48 * d
            c.drawRoundRect(RectF(12 * d, top, 12 * d + w, top + 34 * d), 8 * d, 8 * d, pill)
            c.drawText(l, 24 * d, top + 23 * d, text)
        }
    }

    private fun inset(r: RectF) = RectF(r).also { val i = blue.strokeWidth / 2; it.inset(i, i) }

    companion object {
        fun layoutParams() = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT)
    }
}
