//
//  PageGlassLane.swift — the panel every other destination floats on.
//
//  The main window has no ground. `OmiApp` wears the glass (`WindowGlass.wear`) and installs nothing
//  behind it, so the window is genuinely transparent and what is behind a surface is the user's
//  wallpaper. That is the whole point — panels sit *on* the desktop rather than on a full-bleed slab
//  of glass the window painted for them.
//
//  Search-first pages and Rewind are built that way: each is a set of glass objects with real air
//  between them. **Every other destination was drawn assuming the window's ground was underneath it**,
//  so without this file it renders straight onto the wallpaper. This file is where it gets a surface,
//  and it is one surface for all of them: a page that invents its own panel is the drift `InkGlass`
//  exists to stop.
//
//  ## One tall panel, not a header plus a body
//
//  Home is two objects because it genuinely is two: a place you type and a place you look. A list page
//  has no second object — its header is a title, not an input — so splitting it into a header panel and
//  a body panel would draw a seam where there is no join, which is the "one slab with a rule through
//  it" failure read backwards. So a destination is **one panel, as tall as the page, scrolling inside
//  itself**, and every long page (Conversations, Memories, Tasks, Apps, Settings) is the same shape.
//  Consistency between them is worth more than either answer on its own.
//
//  ## Geometry is delegated, never restated
//
//  The lane is `TopNavigationLayoutMetrics.contentLaneWidth` — the top bar's own lane, which is also
//  the lane Home's two panels take. The corner and the shadow are `InkGlass`'s. Nothing here picks a
//  number that already exists somewhere else, for the reason `QueryShellLayout.panelGap` delegates to
//  `RewindSearchLayout.panelGap`: one product may only have one opinion about how its glass sits, and
//  a second copy of a number is how that opinion quietly becomes two.
//
//  Brand: nothing here picks a colour at all — the surface is `InkGlass`'s (INV-UI-1).
//

import OmiTheme
import SwiftUI

// MARK: - The metrics

/// Where a destination's panel sits and how big it is. Every value is delegated.
enum PageGlassLaneLayout {

  /// The readable lane the panel occupies — **the top bar's own lane, not a second one.**
  ///
  /// The same call Home makes (`QueryShellLayout.laneWidth`), so a page and the navigation above it
  /// share a leading edge and nothing shifts sideways as the user moves between destinations.
  static func laneWidth(for availableWidth: CGFloat) -> CGFloat {
    TopNavigationLayoutMetrics.contentLaneWidth(for: availableWidth)
  }

  /// The corner is the shared one — never a second opinion about 22.
  static var cornerRadius: CGFloat { QueryShellLayout.panelCornerRadius }

  /// The air between the top bar and the panel under it. Home's own top gap, taken from Home rather
  /// than matched by eye: a page that opens a few points lower than Home reads as the whole surface
  /// having jumped on navigation.
  static let topGap: CGFloat = OmiSpacing.sm

  /// Flush with the window's bottom edge so the resize handle sits on the visible panel, not on
  /// an invisible gutter under it.
  static let bottomGap: CGFloat = 0
}

// MARK: - The panel

/// The unconditional shared page panel.
///
/// Route policies belong to their router: it decides whether a page needs this panel.
struct PageGlassLanePanel<Content: View>: View {
  @ViewBuilder var content: () -> Content

  private var shape: RoundedRectangle {
    RoundedRectangle(cornerRadius: PageGlassLaneLayout.cornerRadius, style: .continuous)
  }

  var body: some View {
    GeometryReader { proxy in
      content()
        // The page *is* the panel, so its modals fill it edge to edge and stop at its corner.
        .shellModalScrimBounds(.ownSurface)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        // The page scrolls *inside* the panel, so its rows have to stop at the corner. Without this a
        // list paints straight over the squircle and out onto the wallpaper, which is the clipped-view
        // reading a rounded panel is drawn to avoid.
        .clipShape(shape)
        .inkGlassPanel(cornerRadius: PageGlassLaneLayout.cornerRadius, shadow: .ambient)
        .frame(width: PageGlassLaneLayout.laneWidth(for: proxy.size.width))
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
    .padding(.top, PageGlassLaneLayout.topGap)
    .padding(.bottom, PageGlassLaneLayout.bottomGap)
  }
}

/// A compact ground for transient states mounted directly on the transparent main window.
///
/// Apps and Rewind normally own their full page surfaces, so the shell correctly passes them through
/// without a shared lane. Their loading and error branches still need a surface of their own: bare
/// status text on this window is text painted straight on the wallpaper. Keeping that rule here
/// prevents each asynchronous branch from rebuilding the material, scrim, corner, and placement.
struct TransparentWindowStatusPanel<Content: View>: View {
  var reduceTransparency: Bool? = nil
  @ViewBuilder var content: () -> Content

  var body: some View {
    content()
      .padding(OmiSpacing.xxl)
      .frame(minWidth: 260, minHeight: 140)
      .inkGlassPanel(
        cornerRadius: QueryShellLayout.panelCornerRadius,
        shadow: .ambient,
        reduceTransparency: reduceTransparency
      )
      .frame(maxWidth: .infinity, maxHeight: .infinity)
  }
}
