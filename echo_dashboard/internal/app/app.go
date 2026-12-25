// Package app is the Buddyplan dashboard on the Echo Show: it keeps the settings and the data, follows
// the device's connection, turns touches and keys into actions, and sends the screen. Everything that
// changes its state runs on one goroutine, Run's; other goroutines post functions to it.
package app

import (
	"context"
	"crypto/ed25519"
	"errors"
	"fmt"
	"image"
	"log"
	"net"
	"sync"
	"sync/atomic"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/glance"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/repo"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/syncer"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
)

// The screen sizes supported (REQ-ECH-003): the Echo Show 8's and the Echo Show 5's.
var (
	Show8 = image.Pt(1280, 800)
	Show5 = image.Pt(960, 480)
)

// MinFrameInterval keeps the app under about 30 updates a second (REQ-ECH-004).
const MinFrameInterval = time.Second / 30

// Options are what the app is started with.
type Options struct {
	Env     host.Env
	Version string
	Now     func() time.Time // time.Now when nil
	HTTP    *api.Client      // built from the settings when nil (tests pass their own)
	// ReleaseKey checks updates; update.ReleaseKey when nil (tests pass their own).
	ReleaseKey ed25519.PublicKey
	// ReleasesURL is where the releases' files are; update.ReleasesURL when "" (tests pass their own).
	ReleasesURL string
}

// App is the running dashboard.
type App struct {
	opt   Options
	now   func() time.Time
	store store.Store

	settings store.Settings
	creds    atomic.Pointer[credentials] // read by API calls on other goroutines
	client   *api.Client
	repo     *repo.Repo

	syncStop  context.CancelFunc
	syncer    *syncer.Syncer
	syncState syncer.State
	dashboard data.Dashboard
	hasData   bool
	viewWeek  atomic.Pointer[string] // the Monday on screen, "" for the current week; read by the syncer
	viewDay   atomic.Pointer[string] // the first day on screen on the Echo Show 5, "" for today
	threeDays atomic.Bool            // the agenda shows three days, on the Echo Show 5 (REQ-ECH-007)
	tracker   *data.DayTracker
	glance    glanceState
	voice     voiceState
	look      string // the device's look from protocol 6 (REQ-ECH-051)
	access    accessState
	guid      guidUI
	annc      announceState
	dash      dashUI
	upd       updatesUI
	restarted bool               // an update is in place: Run returns ErrRestart
	stop      context.CancelFunc // ends Run
	dayIdle   time.Duration
	toastTime time.Duration

	view    view
	set     settingsUI
	pin     *pinPad
	editor  editor
	gesture Recognizer

	conn        *host.Conn
	unsupported bool
	shown       *image.RGBA // what the device has, nil after a new connection
	canvas      *ui.Canvas  // the controls of the frame on screen
	dirty       bool
	lastFrame   time.Time
	frameTimer  *time.Timer

	ctx   context.Context // Run's, for work started from the loop
	posts chan func()
	bg    sync.WaitGroup // background work that writes files, waited for on stop (REQ-ECH-006)
}

type credentials struct{ url, token string }

type view int

const (
	viewHome view = iota
	viewSettings
)

// New loads the settings and the cache from the data directory.
func New(opt Options) (*App, error) {
	a := &App{opt: opt, now: opt.Now, store: store.Store{Dir: opt.Env.Data}, posts: make(chan func(), 256),
		dayIdle: DayViewIdle, toastTime: ToastTime}
	if a.now == nil {
		a.now = time.Now
	}
	a.tracker = data.NewDayTracker(func() string { return data.Today(a.now()) })
	st, err := a.store.LoadSettings()
	if err != nil {
		return nil, fmt.Errorf("settings: %w", err)
	}
	a.settings = st
	a.creds.Store(&credentials{url: st.ServerURL, token: st.Token})
	a.client = opt.HTTP
	if a.client == nil {
		a.client = &api.Client{HTTP: api.NewHTTPClient()}
	}
	a.client.BaseURL = func() string { return a.creds.Load().url }
	a.client.Token = func() string { return a.creds.Load().token }
	a.glance.writer = &glance.Writer{Dir: opt.Env.Share, Now: a.now}
	a.initVoice()
	a.initAccess()
	a.initAnnouncements()
	a.guid.init()
	a.repo, err = repo.New(a.client, a.store, a.now)
	if err != nil {
		return nil, err
	}
	if d, ok := a.repo.Cached(a.viewMonday()); ok {
		a.dashboard, a.hasData = d, true // last known data before any request (REQ-DSH-030)
	}
	a.ctx = context.Background()
	if !a.loggedIn() {
		a.showSettings(tabConnectie) // nothing set up yet (REQ-DSH-014)
	}
	return a, nil
}

func (a *App) loggedIn() bool { return a.settings.Token != "" }

func (a *App) theme() ui.Theme { return ui.For(a.dark()) }

// followsLook reports whether the device tells the look (protocol 6), so the app follows it and has
// no dark mode switch of its own (REQ-ECH-051).
func (a *App) followsLook() bool { return a.conn != nil && a.conn.Hello.Protocol >= 6 }

// dark is the look to draw in: the device's from protocol 6, an unknown one as light; before that the
// app's own setting.
func (a *App) dark() bool {
	if a.followsLook() {
		return a.look == "dark"
	}
	return a.settings.DarkMode
}

// post runs f on Run's goroutine.
func (a *App) post(f func()) { a.posts <- f }

// Run serves the device on ln until ctx ends. It keeps syncing whether or not the device is connected
// (REQ-ECH-005).
func (a *App) Run(ctx context.Context, ln net.Listener) error {
	ctx, a.stop = context.WithCancel(ctx)
	defer a.stop()
	a.ctx = ctx
	if a.loggedIn() {
		a.startSync(ctx)
	}
	a.publishGlance() // from the cache, or gone when not set up (REQ-ECH-021)
	a.startGuidance(ctx)
	go a.accept(ctx, ln)
	go func() {
		t := time.NewTicker(DayCheckInterval)
		defer t.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-t.C:
				a.post(func() {
					a.checkDay()
					a.publishGlance() // a new day, or Refresh old (REQ-ECH-021)
				})
			}
		}
	}()
	stop := context.AfterFunc(ctx, func() { ln.Close() })
	defer stop()
	for {
		select {
		case <-ctx.Done():
			a.shutdown()
			if a.restarted {
				return ErrRestart
			}
			return nil
		case f := <-a.posts:
			f()
			a.maybeRender()
		}
	}
}

// restart ends Run with ErrRestart, once the new version is at TECHO5_APP_NEW.
func (a *App) restart() {
	a.restarted = true
	a.stop()
}

// shutdown stops syncing and waits up to 4 seconds for files being written: the device kills the app
// 5 seconds after SIGTERM (REQ-ECH-006).
func (a *App) shutdown() {
	if a.syncStop != nil {
		a.syncStop()
	}
	if a.conn != nil {
		a.conn.Close()
	}
	done := make(chan struct{})
	go func() { a.bg.Wait(); close(done) }()
	select {
	case <-done:
	case <-time.After(4 * time.Second):
		log.Print("app: stopping before background work finished")
	}
}

// background runs f off the loop, counted for shutdown, and then posts its result.
func (a *App) background(f func() func()) {
	a.bg.Add(1)
	go func() {
		defer a.bg.Done()
		if then := f(); then != nil {
			a.post(then)
		}
	}()
}

func (a *App) startSync(ctx context.Context) {
	if a.syncStop != nil {
		a.syncStop()
	}
	sctx, cancel := context.WithCancel(ctx)
	a.syncStop = cancel
	s := syncer.New(a.repo, a.viewMonday)
	s.OnUpdate = func(d data.Dashboard) {
		a.post(func() {
			if a.threeDays.Load() {
				a.reloadView() // the days are put together from the weeks just synced (REQ-ECH-007)
				return
			}
			a.dashboard, a.hasData = d, true
			a.dirty = true
		})
	}
	s.OnState = func(st syncer.State) {
		a.post(func() {
			a.syncState, a.dirty = st, true
			if st == syncer.Syncing {
				a.spin()
			}
			a.glanceSynced(st)
		})
	}
	s.OnAuthRequired = func() { a.post(a.sessionExpired) }
	a.syncer = s
	go s.Run(sctx)
}

// accept takes the device's connections, one at a time; a new one replaces the old.
func (a *App) accept(ctx context.Context, ln net.Listener) {
	for {
		c, err := host.Accept(ln)
		if errors.Is(err, host.ErrProtocol) {
			log.Print(err) // the device was told on its page (REQ-ECH-002)
			continue
		}
		if err != nil {
			if ctx.Err() != nil {
				return
			}
			log.Printf("app: accept: %v", err)
			time.Sleep(time.Second)
			continue
		}
		a.post(func() { a.attach(c) })
		go func() {
			for {
				e, err := c.Next()
				if err != nil {
					a.post(func() { a.detach(c) })
					return
				}
				a.post(func() { a.input(c, e) })
			}
		}()
	}
}

func (a *App) attach(c *host.Conn) {
	if a.conn != nil {
		a.conn.Close()
	}
	a.conn, a.shown, a.canvas = c, nil, nil
	a.look = c.Hello.Look
	a.editor.cancel() // the keyboard belonged to the old connection
	a.gesture = Recognizer{}
	size := image.Pt(c.Hello.W, c.Hello.H)
	a.unsupported = size != Show8 && size != Show5
	if a.unsupported {
		_ = c.Problem(fmt.Sprintf("Dit scherm (%d×%d) wordt nog niet ondersteund.", c.Hello.W, c.Hello.H))
		return
	}
	a.setThreeDays(size == Show5)
	a.dirty = true
	a.lastFrame = time.Time{} // the whole screen at once (REQ-ECH-004)
}

func (a *App) detach(c *host.Conn) {
	if a.conn != c {
		return
	}
	a.conn, a.shown, a.canvas = nil, nil, nil
	a.editor.cancel()
}

func (a *App) input(c *host.Conn, e host.Event) {
	if a.conn != c || a.unsupported {
		return
	}
	if e.T == "look" {
		if e.Mode != a.look {
			a.look = e.Mode
			a.dirty = true
		}
		return
	}
	if e.T == "text" || e.T == "key" {
		if a.editor.key(e) {
			a.dirty = true
		}
		return
	}
	if e.T == "down" || e.T == "tap" {
		a.touched()
	}
	g, ok := a.gesture.Feed(e)
	if !ok || a.canvas == nil {
		return
	}
	if g.Kind != Tap {
		if a.swipe(g) {
			a.dirty = true
		}
		return
	}
	if h, ok := a.canvas.HitAt(g.At); ok && h.Action != nil {
		h.Action()
		a.dirty = true
	}
}

// editField opens the device's keyboard for in.
func (a *App) editField(in *TextInput) {
	if a.conn == nil {
		return
	}
	if err := a.conn.Keyboard(a.editor.begin(in)); err != nil {
		a.editor.cancel()
	}
}

// maybeRender draws when something changed and the last frame is long enough ago.
func (a *App) maybeRender() {
	if !a.dirty || a.conn == nil || a.unsupported {
		return
	}
	wait := MinFrameInterval - time.Since(a.lastFrame) // monotonic: the wall clock may be set meanwhile
	if wait > 0 && !a.lastFrame.IsZero() {
		if a.frameTimer == nil {
			a.frameTimer = time.AfterFunc(wait, func() { a.post(func() { a.frameTimer = nil }) })
		}
		return
	}
	a.render()
}

// Frame draws the current screen at the connection's size.
func (a *App) Frame(w, h int) *ui.Canvas {
	c := ui.NewCanvas(image.NewRGBA(image.Rect(0, 0, w, h)))
	th := a.theme()
	switch a.view {
	case viewSettings:
		a.drawSettings(c, th)
	default:
		a.drawHome(c, th)
		a.drawGuidance(c, th) // the full 'now' screen, over the dashboard (REQ-DSH-060)
		if a.dash.popup != nil {
			a.drawTaskPopup(c, th, *a.dash.popup)
		}
		if a.dash.expired {
			a.drawExpired(c, th)
		}
	}
	if a.pin != nil {
		a.pin.draw(c, th)
	}
	if a.dash.toast != "" {
		drawToast(c, a.dash.toast)
	}
	if a.upd.offer != nil {
		a.drawUpdatePrompt(c, th, *a.upd.offer)
	}
	if a.upd.installing {
		drawInstalling(c, th)
	}
	return c
}

func (a *App) render() {
	c := a.Frame(a.conn.Hello.W, a.conn.Hello.H)
	r := changed(a.shown, c.Img)
	if !r.Empty() {
		if err := a.conn.DrawRaw(c.Img, r); err != nil {
			return // the reader sees the connection go
		}
	}
	a.shown, a.canvas, a.dirty, a.lastFrame = c.Img, c, false, time.Now()
}

// changed is the smallest rectangle in which next differs from prev; all of next without prev.
func changed(prev, next *image.RGBA) image.Rectangle {
	if prev == nil || prev.Rect != next.Rect {
		return next.Rect
	}
	r := image.Rectangle{}
	w := next.Rect.Dx() * 4
	for y := 0; y < next.Rect.Dy(); y++ {
		a := prev.Pix[y*prev.Stride : y*prev.Stride+w]
		b := next.Pix[y*next.Stride : y*next.Stride+w]
		first, last := -1, -1
		for i := 0; i < w; i += 4 {
			if a[i] != b[i] || a[i+1] != b[i+1] || a[i+2] != b[i+2] {
				if first < 0 {
					first = i / 4
				}
				last = i / 4
			}
		}
		if first >= 0 {
			r = r.Union(image.Rect(first, y, last+1, y+1))
		}
	}
	return r
}
