package app

// openSettings asks the PIN first when one is set and the app is logged in (REQ-DSH-011).
func (a *App) openSettings() {
	if !a.loggedIn() {
		a.showSettings(tabConnectie)
		return
	}
	a.withPin(func() { a.showSettings(tabConnectie) })
}

// withPin runs then, after the PIN when one is set.
func (a *App) withPin(then func()) {
	if !a.settings.PinEnabled || a.settings.Pin == "" {
		then()
		return
	}
	a.pin = &pinPad{
		title: "Voer pincode in",
		check: func(pin string) (bool, string) {
			if pin != a.settings.Pin {
				return false, "Onjuiste pincode"
			}
			a.pin = nil
			then()
			return true, ""
		},
		onCancel: func() { a.pin = nil },
	}
}
