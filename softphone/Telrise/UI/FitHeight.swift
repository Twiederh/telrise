import SwiftUI

/// Staucht den Inhalt einer ScrollView auf die sichtbare Höhe, soweit er das hergibt (iPhone SE, Anzeigezoom).
/// Nachgeben können nur `ScalingBlock`s, alles andere behält seine Höhe. Reicht das nicht, wird gescrollt.
struct FitHeight: Layout {
    /// Sichtbare Höhe; 0 = noch nicht gemessen
    var available: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        guard let content = subviews.first else { return .zero }
        let ideal = content.sizeThatFits(.init(width: proposal.width, height: nil))
        guard available > 0, ideal.height > available else { return ideal }
        return content.sizeThatFits(.init(width: proposal.width, height: available))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        subviews.first?.place(at: bounds.origin, proposal: .init(bounds.size))
    }
}

/// Block mit fester Wunschhöhe, der sich bis `minScale` verkleinern lässt. Der Inhalt bekommt den Faktor (höchstens 1)
/// und muss damit alle seine Maße malnehmen.
struct ScalingBlock<Content: View>: View {
    let height: CGFloat
    let minScale: CGFloat
    @ViewBuilder let content: (CGFloat) -> Content

    var body: some View {
        GeometryReader { g in
            content(min(1, max(minScale, g.size.height / height)))
                .frame(maxWidth: .infinity)
        }
        .frame(minHeight: height * minScale, idealHeight: height, maxHeight: height)
    }
}

extension View {
    func fitHeight(_ available: CGFloat) -> some View { FitHeight(available: available) { self } }
}
