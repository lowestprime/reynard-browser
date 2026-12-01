//
//  PageZoomActionBar.swift
//  Reynard
//
//  Created by Minh Ton on 28/6/26.
//

import UIKit

final class PageZoomActionBar: UIView {
    private enum UX {
        static var controlsHeight: CGFloat {
            return 76
        }
        static var controlsWidth: CGFloat {
            return 272
        }
        static var controlButtonWidth: CGFloat {
            return (controlsWidth - separatorWidth * 2) / 3
        }
        static let separatorWidth: CGFloat = 1
        static var controlsCornerRadius: CGFloat { return controlsHeight / 2 }
        static let percentFontSize: CGFloat = 16
        static let controlSymbolPointSize: CGFloat = 14
        static let animationDuration: TimeInterval = 0.12
        static let bounceScale: CGFloat = 1.3
        static let bounceReturnDuration: TimeInterval = 0.75
        static let bounceDamping: CGFloat = 0.5
        static let backgroundAlpha: CGFloat = 0.34
        static let disabledAlpha: CGFloat = 0.32
        static let shadowOpacity: Float = 0.14
        static let shadowRadius: CGFloat = 8
        static let shadowOffset = CGSize(width: 0, height: 3)
        static let borderWidth: CGFloat = 0.5
    }
    
    static let zoomLevels = PageZoomLevels.all
    
    var onZoomOut: (() -> Void)?
    var onZoomIn: (() -> Void)?
    var onReset: (() -> Void)?
    var onZoomLevelChange: ((Int) -> Void)?
    
    private(set) var zoomLevel = Prefs.BrowsingSettings.defaultPageZoomLevel
    
    private let backgroundView: UIVisualEffectView = {
        let view = UIVisualEffectView(effect: UIBlurEffect(style: .systemChromeMaterial))
        view.translatesAutoresizingMaskIntoConstraints = false
        view.contentView.backgroundColor = UIColor.systemBackground.withAlphaComponent(UX.backgroundAlpha)
        return view
    }()
    
    private let controlsShadowView: UIView = {
        let view = UIView()
        view.translatesAutoresizingMaskIntoConstraints = false
        view.backgroundColor = .clear
        view.layer.cornerCurve = .continuous
        view.layer.cornerRadius = UX.controlsCornerRadius
        view.layer.shadowOpacity = UX.shadowOpacity
        view.layer.shadowRadius = UX.shadowRadius
        view.layer.shadowOffset = UX.shadowOffset
        view.layer.shadowColor = UIColor.black.cgColor
        return view
    }()
    
    private let controlsBackground: UIVisualEffectView = {
        let view = UIVisualEffectView(effect: UIBlurEffect(style: .systemMaterial))
        view.translatesAutoresizingMaskIntoConstraints = false
        view.contentView.backgroundColor = UIColor { traitCollection in
            let backgroundColor: UIColor = traitCollection.userInterfaceStyle == .dark
            ? .tertiarySystemBackground.withAlphaComponent(0.8)
            : .systemBackground.withAlphaComponent(0.8)
            return backgroundColor.resolvedColor(with: traitCollection)
        }
        view.layer.cornerCurve = .continuous
        view.layer.cornerRadius = UX.controlsCornerRadius
        view.layer.borderWidth = UX.borderWidth
        view.layer.borderColor = UIColor.separator.withAlphaComponent(0.2).cgColor
        view.clipsToBounds = true
        return view
    }()
    
    private lazy var zoomOutButton = makeControlButton(named: "reynard.minus", action: #selector(zoomOutTapped))
    private lazy var zoomInButton = makeControlButton(named: "reynard.plus", action: #selector(zoomInTapped))
    
    private lazy var resetButton: UIButton = {
        let button = UIButton(type: .system)
        button.translatesAutoresizingMaskIntoConstraints = false
        button.titleLabel?.font = UIFont.systemFont(ofSize: UX.percentFontSize, weight: .regular)
        button.setTitleColor(.secondaryLabel, for: .normal)
        button.addTarget(self, action: #selector(resetTapped), for: .touchUpInside)
        return button
    }()
    
    private lazy var zoomSlider: UISlider = {
        let slider = UISlider()
        slider.translatesAutoresizingMaskIntoConstraints = false
        slider.minimumValue = 0
        slider.maximumValue = Float(PageZoomLevels.all.count - 1)
        slider.isContinuous = true
        slider.accessibilityLabel = "Page Zoom"
        slider.addTarget(self, action: #selector(sliderChanged), for: .valueChanged)
        return slider
    }()

    @objc private func sliderChanged() {
        let index = min(max(Int(zoomSlider.value.rounded()), 0), PageZoomLevels.all.count - 1)
        let level = PageZoomLevels.all[index]
        guard level != zoomLevel else { return }
        setZoomLevel(level)
        onZoomLevelChange?(level)
    }

    private let leadingSeparator = PageZoomActionBar.makeSeparator()
    private let trailingSeparator = PageZoomActionBar.makeSeparator()
    
    // MARK: - Lifecycle
    
    override init(frame: CGRect) {
        super.init(frame: frame)
        configureAppearance()
        configureHierarchy()
        configureConstraints()
        setZoomLevel(zoomLevel)
    }
    
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }
    
    override func layoutSubviews() {
        super.layoutSubviews()
        controlsShadowView.layer.shadowPath = UIBezierPath(
            roundedRect: controlsShadowView.bounds,
            cornerRadius: UX.controlsCornerRadius
        ).cgPath
    }
    
    override func hitTest(_ point: CGPoint, with event: UIEvent?) -> UIView? {
        if #available(iOS 26.0, *), !controlsShadowView.frame.contains(point) { return nil }
        return super.hitTest(point, with: event)
    }
    
    // MARK: - Presentation
    
    @available(iOS 26.0, *)
    func setModernContentHidden(_ hidden: Bool) {
        let effect = UIGlassEffect(style: .regular)
        effect.isInteractive = true
        controlsBackground.effect = hidden ? nil : effect
        controlsBackground.contentView.alpha = hidden ? 0 : 1
    }
    
    // MARK: - Updates
    
    func setZoomLevel(_ level: Int) {
        zoomLevel = PageZoomActionBar.zoomLevels.contains(level) ? level : Prefs.BrowsingSettings.defaultPageZoomLevel
        resetButton.setTitle(PageZoomLevels.displayText(for: zoomLevel), for: .normal)
        zoomSlider.value = Float(PageZoomLevels.all.firstIndex(of: zoomLevel) ?? 0)
        zoomSlider.accessibilityValue = PageZoomLevels.displayText(for: zoomLevel)
        zoomOutButton.isEnabled = zoomLevel > PageZoomActionBar.zoomLevels.first!
        zoomInButton.isEnabled = zoomLevel < PageZoomActionBar.zoomLevels.last!
        zoomOutButton.alpha = zoomOutButton.isEnabled ? 1 : UX.disabledAlpha
        zoomInButton.alpha = zoomInButton.isEnabled ? 1 : UX.disabledAlpha
    }
    
    func nextZoomLevel() -> Int {
        guard let index = PageZoomActionBar.zoomLevels.firstIndex(of: zoomLevel) else {
            return Prefs.BrowsingSettings.defaultPageZoomLevel
        }
        return PageZoomActionBar.zoomLevels[min(index + 1, PageZoomActionBar.zoomLevels.count - 1)]
    }
    
    func previousZoomLevel() -> Int {
        guard let index = PageZoomActionBar.zoomLevels.firstIndex(of: zoomLevel) else {
            return Prefs.BrowsingSettings.defaultPageZoomLevel
        }
        return PageZoomActionBar.zoomLevels[max(index - 1, 0)]
    }
    
    // MARK: - Actions
    
    @objc private func zoomOutTapped() {
        animatePillTap()
        onZoomOut?()
    }
    
    @objc private func zoomInTapped() {
        animatePillTap()
        onZoomIn?()
    }
    
    @objc private func resetTapped() {
        animatePillTap()
        onReset?()
    }
    
    private func animatePillTap() {
        guard #available(iOS 26.0, *), !UIAccessibility.isReduceMotionEnabled else { return }
        UIView.animate(
            withDuration: UX.animationDuration,
            delay: 0,
            options: [.beginFromCurrentState, .allowUserInteraction]
        ) {
            self.controlsShadowView.transform = CGAffineTransform(scaleX: UX.bounceScale, y: UX.bounceScale)
        } completion: { finished in
            guard finished else { return }
            UIView.animate(
                withDuration: UX.bounceReturnDuration,
                delay: 0,
                usingSpringWithDamping: UX.bounceDamping,
                initialSpringVelocity: 0,
                options: [.beginFromCurrentState, .allowUserInteraction]
            ) {
                self.controlsShadowView.transform = .identity
            }
        }
    }
    
    // MARK: - View Setup
    
    private func configureAppearance() {
        translatesAutoresizingMaskIntoConstraints = false
        backgroundColor = .clear
        if #available(iOS 26.0, *) {
            backgroundView.isHidden = true
            setModernContentHidden(false)
            controlsBackground.contentView.backgroundColor = .clear
            controlsBackground.layer.borderWidth = 0
            controlsBackground.layer.cornerRadius = 0
            controlsBackground.cornerConfiguration = .capsule()
            controlsBackground.clipsToBounds = false
            controlsShadowView.layer.shadowOpacity = 0
        }
    }
    
    private func configureHierarchy() {
        addSubview(backgroundView)
        addSubview(controlsShadowView)
        controlsShadowView.addSubview(controlsBackground)
        [zoomOutButton, leadingSeparator, resetButton, trailingSeparator, zoomInButton, zoomSlider].forEach {
            controlsBackground.contentView.addSubview($0)
        }
    }
    
    private func configureConstraints() {
        NSLayoutConstraint.activate([
            backgroundView.topAnchor.constraint(equalTo: topAnchor),
            backgroundView.leadingAnchor.constraint(equalTo: leadingAnchor),
            backgroundView.trailingAnchor.constraint(equalTo: trailingAnchor),
            backgroundView.bottomAnchor.constraint(equalTo: bottomAnchor),
            
            controlsShadowView.centerXAnchor.constraint(equalTo: centerXAnchor),
            controlsShadowView.centerYAnchor.constraint(equalTo: centerYAnchor),
            controlsShadowView.widthAnchor.constraint(equalToConstant: UX.controlsWidth),
            controlsShadowView.heightAnchor.constraint(equalToConstant: UX.controlsHeight),
            
            controlsBackground.topAnchor.constraint(equalTo: controlsShadowView.topAnchor),
            controlsBackground.leadingAnchor.constraint(equalTo: controlsShadowView.leadingAnchor),
            controlsBackground.trailingAnchor.constraint(equalTo: controlsShadowView.trailingAnchor),
            controlsBackground.bottomAnchor.constraint(equalTo: controlsShadowView.bottomAnchor),
            
            zoomOutButton.leadingAnchor.constraint(equalTo: controlsBackground.contentView.leadingAnchor),
            zoomOutButton.topAnchor.constraint(equalTo: controlsBackground.contentView.topAnchor),
            zoomOutButton.heightAnchor.constraint(equalToConstant: 42),
            zoomOutButton.widthAnchor.constraint(equalToConstant: UX.controlButtonWidth),
            
            leadingSeparator.leadingAnchor.constraint(equalTo: zoomOutButton.trailingAnchor),
            leadingSeparator.centerYAnchor.constraint(equalTo: resetButton.centerYAnchor),
            leadingSeparator.widthAnchor.constraint(equalToConstant: UX.separatorWidth),
            leadingSeparator.heightAnchor.constraint(equalToConstant: 18),
            
            resetButton.leadingAnchor.constraint(equalTo: leadingSeparator.trailingAnchor),
            resetButton.topAnchor.constraint(equalTo: controlsBackground.contentView.topAnchor),
            resetButton.heightAnchor.constraint(equalToConstant: 42),
            
            trailingSeparator.leadingAnchor.constraint(equalTo: resetButton.trailingAnchor),
            trailingSeparator.centerYAnchor.constraint(equalTo: resetButton.centerYAnchor),
            trailingSeparator.widthAnchor.constraint(equalToConstant: UX.separatorWidth),
            trailingSeparator.heightAnchor.constraint(equalToConstant: 18),
            
            zoomInButton.leadingAnchor.constraint(equalTo: trailingSeparator.trailingAnchor),
            zoomInButton.trailingAnchor.constraint(equalTo: controlsBackground.contentView.trailingAnchor),
            zoomInButton.topAnchor.constraint(equalTo: controlsBackground.contentView.topAnchor),
            zoomInButton.heightAnchor.constraint(equalToConstant: 42),
            zoomInButton.widthAnchor.constraint(equalToConstant: UX.controlButtonWidth),
            zoomSlider.leadingAnchor.constraint(equalTo: controlsBackground.contentView.leadingAnchor, constant: 22),
            zoomSlider.trailingAnchor.constraint(equalTo: controlsBackground.contentView.trailingAnchor, constant: -22),
            zoomSlider.topAnchor.constraint(equalTo: resetButton.bottomAnchor),
            zoomSlider.bottomAnchor.constraint(equalTo: controlsBackground.contentView.bottomAnchor, constant: -8),
            
        ])
    }
    
    private func makeControlButton(named: String, action: Selector) -> UIButton {
        let button = UIButton(type: .system)
        button.translatesAutoresizingMaskIntoConstraints = false
        let configuration = UIImage.SymbolConfiguration(pointSize: UX.controlSymbolPointSize, weight: .regular)
        button.setImage(UIImage(named: named, in: .main, with: configuration), for: .normal)
        BrowserAppearance.applyAccent(to: button)
        button.addTarget(self, action: action, for: .touchUpInside)
        return button
    }
    
    private static func makeSeparator() -> UIView {
        let view = UIView()
        view.translatesAutoresizingMaskIntoConstraints = false
        view.backgroundColor = .separator
        return view
    }
}
