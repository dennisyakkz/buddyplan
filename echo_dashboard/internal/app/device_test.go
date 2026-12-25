package app

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"image"
	"io"
	"net"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/syncer"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/update"
)

// message is one message from the app as the device receives it.
type message struct {
	kind    byte
	rect    image.Rectangle // kind 7
	text    string          // kind 2 and 5
	payload []byte
}

// device stands in for the TECHO5 daemon on one connection.
type device struct {
	t    *testing.T
	c    net.Conn
	msgs chan message
}

func dial(t *testing.T, socket string, hello host.Hello) *device {
	t.Helper()
	var c net.Conn
	var err error
	for range 100 {
		if c, err = net.Dial("unix", socket); err == nil {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	if err != nil {
		t.Fatal(err)
	}
	d := &device{t: t, c: c, msgs: make(chan message, 64)}
	b, _ := json.Marshal(hello)
	if _, err := c.Write(append(b, '\n')); err != nil {
		t.Fatal(err)
	}
	go func() {
		defer close(d.msgs)
		for {
			var hdr [5]byte
			if _, err := io.ReadFull(c, hdr[:]); err != nil {
				return
			}
			p := make([]byte, binary.BigEndian.Uint32(hdr[:4])-1)
			if _, err := io.ReadFull(c, p); err != nil {
				return
			}
			m := message{kind: hdr[4], payload: p}
			switch m.kind {
			case 7:
				v := func(i int) int { return int(binary.BigEndian.Uint16(p[2*i:])) }
				m.rect = image.Rect(v(0), v(1), v(0)+v(2), v(1)+v(3))
				if len(p) != 8+m.rect.Dx()*m.rect.Dy()*4 {
					m.text = "bad size"
				}
			case 2, 5:
				m.text = string(p)
			}
			d.msgs <- m
		}
	}()
	return d
}

func (d *device) next() message {
	d.t.Helper()
	select {
	case m, ok := <-d.msgs:
		if !ok {
			d.t.Fatal("connection closed")
		}
		return m
	case <-time.After(3 * time.Second):
		d.t.Fatal("no message from the app")
	}
	return message{}
}

// quiet is true when the app sends nothing for a moment.
func (d *device) quiet() bool {
	select {
	case m, ok := <-d.msgs:
		if ok {
			d.t.Logf("unexpected message kind %d %v %q", m.kind, m.rect, m.text)
		}
		return !ok
	case <-time.After(150 * time.Millisecond):
		return true
	}
}

func (d *device) send(e host.Event) {
	b, _ := json.Marshal(e)
	if _, err := d.c.Write(append(b, '\n')); err != nil {
		d.t.Fatal(err)
	}
}

func (d *device) tap(p image.Point) { d.send(host.Event{T: "tap", X: p.X, Y: p.Y}) }

var (
	show8 = host.Hello{Protocol: 1, Name: "Keuken", W: 1280, H: 800}
	show5 = host.Hello{Protocol: 1, Name: "Slaapkamer", W: 960, H: 480}
)

type running struct {
	app    *App
	socket string
	data   string
	cancel context.CancelFunc
	done   chan error
}

// start runs an app on a fresh data directory, with settings written there first.
func start(t *testing.T, st *store.Settings, opts ...func(*Options)) *running {
	t.Helper()
	dir, err := os.MkdirTemp("", "be") // short: a unix socket path is limited to about 100 bytes
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.RemoveAll(dir) })
	data := filepath.Join(dir, "data")
	if st != nil {
		if err := (store.Store{Dir: data}).SaveSettings(*st); err != nil {
			t.Fatal(err)
		}
	}
	r := &running{socket: filepath.Join(dir, "s"), data: data, done: make(chan error, 1)}
	o := Options{Env: host.Env{Socket: r.socket, Data: data, OSVersion: "v1.0.0"}, Version: "test"}
	for _, f := range opts {
		f(&o)
	}
	r.app, err = New(o)
	if err != nil {
		t.Fatal(err)
	}
	ln, err := host.Listen(r.socket)
	if err != nil {
		t.Fatal(err)
	}
	var ctx context.Context
	ctx, r.cancel = context.WithCancel(context.Background())
	go func() { r.done <- r.app.Run(ctx, ln) }()
	t.Cleanup(func() { r.cancel(); <-r.done })
	return r
}

// onLoop runs f on the app's goroutine and waits for it.
func (r *running) onLoop(f func()) {
	done := make(chan struct{})
	r.app.post(func() { f(); r.app.dirty = true; close(done) }) // a change made here is drawn too
	<-done
}

// eventually waits until cond, checked on the app's goroutine, holds.
func (r *running) eventually(t *testing.T, what string, cond func() bool) {
	t.Helper()
	for range 200 {
		var ok bool
		r.onLoop(func() { ok = cond() })
		if ok {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("never: %s", what)
}

// hit is where the control id is on the screen the device has.
func (r *running) hit(t *testing.T, id string) image.Point {
	t.Helper()
	var p image.Point
	var ok bool
	for range 50 {
		r.onLoop(func() {
			if r.app.canvas != nil {
				var h ui.Hit
				h, ok = r.app.canvas.Find(id)
				p = h.Rect.Min.Add(h.Rect.Size().Div(2))
			}
		})
		if ok {
			return p
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("no control %q on screen", id)
	return p
}

// VER-ECH-004, VER-ECH-003 (REQ-ECH-004, REQ-ECH-003): the whole screen first on every connection, at
// the Echo Show 8's or the Echo Show 5's size, then only what changed.
func TestWholeScreenOnEveryConnection(t *testing.T) {
	r := start(t, nil)
	for i, hello := range []host.Hello{show8, show5, show8} {
		whole := image.Rect(0, 0, hello.W, hello.H)
		d := dial(t, r.socket, hello)
		m := d.next()
		if m.kind != 7 || m.rect != whole || m.text != "" {
			t.Fatalf("connection %d: first message kind %d %v %s", i, m.kind, m.rect, m.text)
		}
		d.tap(r.hit(t, "tab:Systeem"))
		m = d.next()
		if m.kind != 7 || m.rect == whole || m.rect.Empty() || !m.rect.In(whole) {
			t.Errorf("connection %d: update kind %d %v", i, m.kind, m.rect)
		}
		r.onLoop(func() { r.app.set.tab = tabConnectie })
		d.c.Close()
	}
}

// VER-ECH-003 (REQ-ECH-003): another size gets the problem message and no picture.
func TestOtherScreenSizeIsNotSupported(t *testing.T) {
	r := start(t, nil)
	d := dial(t, r.socket, host.Hello{Protocol: 1, W: 1024, H: 600})
	if m := d.next(); m.kind != 2 || m.text != "Dit scherm (1024×600) wordt nog niet ondersteund." {
		t.Errorf("got kind %d %q", m.kind, m.text)
	}
	d.tap(image.Pt(100, 100))
	if !d.quiet() {
		t.Error("the app drew on an unsupported screen")
	}
}

// VER-ECH-002 (REQ-ECH-002): a protocol version the app does not speak is told so and closed; the next
// connection works.
func TestOtherProtocolVersion(t *testing.T) {
	r := start(t, nil)
	d := dial(t, r.socket, host.Hello{Protocol: 8, W: 1280, H: 800})
	if m := d.next(); m.kind != 2 || m.text != "Deze app spreekt protocol 1 tot en met 7, het apparaat 8." {
		t.Errorf("got kind %d %q", m.kind, m.text)
	}
	if _, ok := <-d.msgs; ok {
		t.Error("connection stays open")
	}
	if m := dial(t, r.socket, show8).next(); m.kind != 7 {
		t.Errorf("next connection got kind %d", m.kind)
	}
	v2 := show8
	v2.Protocol = 2
	if m := dial(t, r.socket, v2).next(); m.kind != 7 {
		t.Errorf("a protocol 2 connection got kind %d", m.kind)
	}
	for _, v := range []int{3, 4} {
		hello := show8
		hello.Protocol = v
		if m := dial(t, r.socket, hello).next(); m.kind != 7 {
			t.Errorf("a protocol %d connection got kind %d", v, m.kind)
		}
	}
}

// VER-ECH-014 (REQ-ECH-014, REQ-DSH-011): with a PIN set the settings ask it on the app's own keypad,
// without the device's keyboard; a wrong PIN says so, the right one opens the settings.
func TestPinBeforeSettings(t *testing.T) {
	r := start(t, &store.Settings{ServerURL: "http://127.0.0.1:1", Token: "tok", LoggedInAs: "Ouder", DeviceID: "d", PinEnabled: true, Pin: "1234"})
	d := dial(t, r.socket, show8)
	d.next()
	d.tap(r.hit(t, "settings"))
	for _, k := range "1235" {
		d.tap(r.hit(t, "pin:"+string(k)))
	}
	r.eventually(t, "wrong PIN refused", func() bool {
		return r.app.pin != nil && r.app.pin.err == "Onjuiste pincode" && r.app.view == viewHome
	})
	for _, k := range "1234" {
		d.tap(r.hit(t, "pin:"+string(k)))
	}
	r.hit(t, "close") // the settings are on screen
	for {
		select {
		case m := <-d.msgs:
			if m.kind == 5 {
				t.Fatalf("the device's keyboard was asked for: %s", m.text)
			}
			continue
		default:
		}
		break
	}

	// ✕ on the keypad returns to the dashboard.
	d.tap(r.hit(t, "close"))
	d.tap(r.hit(t, "settings"))
	d.tap(r.hit(t, "pin:✕"))
	r.eventually(t, "back on the dashboard", func() bool { return r.app.pin == nil && r.app.view == viewHome })
}

func TestNoPinWithoutLogin(t *testing.T) {
	r := start(t, &store.Settings{DeviceID: "d", PinEnabled: true, Pin: "1234"})
	d := dial(t, r.socket, show8)
	d.next()
	d.tap(r.hit(t, "close"))
	d.tap(r.hit(t, "settings"))
	r.hit(t, "tab:Connectie")
	r.eventually(t, "settings without PIN", func() bool { return r.app.pin == nil && r.app.view == viewSettings })
}

// VER-ECH-012 (REQ-ECH-012): no control within 20 pixels of the left, top or right edge.
func TestControlsClearOfTheEdges(t *testing.T) {
	r := start(t, &store.Settings{Token: "tok", DeviceID: "d", PinEnabled: true, Pin: "1234"})
	screens := map[string]func(){
		"home": func() { r.app.view, r.app.pin = viewHome, nil },
		"pin":  func() { r.app.view = viewHome; r.app.openSettings() },
		"taken": func() {
			r.app.pin = nil
			r.app.showSettings(tabTaken)
			r.app.set.usersState = usersLoaded
			for i := range 30 {
				r.app.set.users = append(r.app.set.users, api.AppUser{ID: i, Name: "Persoon", ProfileColor: "groen"})
			}
			r.app.settings.UserEnabled = map[int]bool{}
		},
		"choose pin": func() { r.app.showSettings(tabBeveiliging); r.app.set.pinOn = true; r.app.choosePin() },
		"dashboard": func() {
			r.app.pin, r.app.view, r.app.hasData, r.app.syncState = nil, viewHome, true, syncer.Offline
			r.app.dashboard = data.Dashboard{
				WeekDays: []data.WeekDay{{ISO: "2026-11-30"}, {}, {}, {}, {}, {}, {}},
				Calendar: []data.PersonCalendar{{Name: "Kind"}},
			}
			for i := range 20 {
				r.app.dashboard.Todo = append(r.app.dashboard.Todo, data.TodoItem{ID: strconv.Itoa(i), Title: "Taak"})
			}
		},
		"day view": func() { r.app.openDayView(0, data.WeekDay{}, "") },
		"task":     func() { r.app.closeDayView(); r.app.dash.popup = &data.TodoItem{ID: "1"} },
		"expired":  func() { r.app.dash.popup, r.app.dash.expired = nil, true },
		"update": func() {
			r.app.dash.expired = false
			r.app.showSettings(tabUpdates)
			r.app.upd.status = msgAvailable
			r.app.upd.offer = &update.Release{Version: "1.1.0"}
		},
	}
	for i, name := range tabNames {
		screens["tab "+name] = func() {
			r.app.pin = nil
			r.app.showSettings(settingsTab(i))
			r.app.set.pinOn, r.app.set.feedback = true, msgLoginFailed
		}
	}
	for _, size := range []image.Point{Show8, Show5} {
		for name, set := range screens {
			r.onLoop(func() {
				// Each screen from the dashboard, whatever was tested before it.
				r.app.view, r.app.pin, r.app.upd.offer = viewHome, nil, nil
				r.app.dash.popup, r.app.dash.expired, r.app.dash.day = nil, false, nil
				set()
				c := r.app.Frame(size.X, size.Y)
				for _, h := range c.Hits {
					if h.ID == "popup-outside" {
						continue // the backdrop: a tap anywhere beside the popup closes it
					}
					if h.Rect.Min.X < 20 || h.Rect.Min.Y < 20 || h.Rect.Max.X > size.X-20 || h.Rect.Max.Y > size.Y {
						t.Errorf("%v %s: control %q at %v", size, name, h.ID, h.Rect)
					}
					if strings.HasPrefix(h.ID, "pin:") && (h.Rect.Dx() < MinPinKey || h.Rect.Dy() < MinPinKey) {
						t.Errorf("%v %s: key %q is %v", size, name, h.ID, h.Rect.Size())
					}
				}
				for _, id := range map[string][]string{"tab Connectie": {"login", "field:pass"}, "pin": {"pin:0", "pin:✕"}, "task": {"done"}}[name] {
					if _, ok := c.Find(id); !ok {
						t.Errorf("%v %s: no %q", size, name, id)
					}
				}
			})
		}
	}
}

// VER-ECH-006 (REQ-ECH-006): Run returns at once when asked to stop.
func TestStopsWhenAsked(t *testing.T) {
	r := start(t, nil)
	dial(t, r.socket, show8).next()
	begin := time.Now()
	r.cancel()
	select {
	case err := <-r.done:
		r.done <- err // for the cleanup
		if d := time.Since(begin); d > time.Second {
			t.Errorf("took %v", d)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("did not stop")
	}
}

func TestChangedRectangle(t *testing.T) {
	a := image.NewRGBA(image.Rect(0, 0, 100, 50))
	b := image.NewRGBA(image.Rect(0, 0, 100, 50))
	if r := changed(nil, b); r != b.Rect {
		t.Errorf("no previous: %v", r)
	}
	if r := changed(a, b); !r.Empty() {
		t.Errorf("same: %v", r)
	}
	b.Pix[b.PixOffset(10, 5)] = 1
	b.Pix[b.PixOffset(40, 20)+2] = 1
	if r := changed(a, b); r != image.Rect(10, 5, 41, 21) {
		t.Errorf("got %v", r)
	}
}
