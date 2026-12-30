// Cloud Club draws the Show's idle face. All dialogue stays in Mira Kids.
package main

import (
	"bytes"
	"context"
	"embed"
	"fmt"
	"image"
	"image/color"
	"image/draw"
	"image/jpeg"
	"os"
	"os/signal"
	"syscall"
	"time"
	_ "time/tzdata"

	api "github.com/HuskerMinion/techo5/echod/pkg/addonapi"
	"golang.org/x/image/font"
	"golang.org/x/image/font/opentype"
	"golang.org/x/image/math/fixed"
)

//go:embed art/*.jpg art/Bold.ttf
var art embed.FS

func phase(t time.Time) int {
	m := t.Hour()*60 + t.Minute()
	switch {
	case m < 390 || m >= 1170:
		return 0
	case m < 720:
		return 1
	default:
		return 2
	}
}

func picture(name string) (*image.RGBA, error) {
	b, e := art.ReadFile("art/" + name + ".jpg")
	if e != nil {
		return nil, e
	}
	src, e := jpeg.Decode(bytes.NewReader(b))
	if e != nil {
		return nil, e
	}
	img := image.NewRGBA(src.Bounds())
	draw.Draw(img, img.Rect, src, image.Point{}, draw.Src)
	return img, nil
}

func clock(t time.Time) (*image.RGBA, error) {
	i := phase(t)
	img, err := picture(fmt.Sprintf("sky%d", i))
	if err != nil {
		return nil, err
	}
	if i == 0 {
		draw.Draw(img, img.Rect, image.NewUniform(color.RGBA{0, 0, 0, 130}), image.Point{}, draw.Over)
	}
	raw, err := art.ReadFile("art/Bold.ttf")
	if err != nil {
		return nil, err
	}
	family, err := opentype.Parse(raw)
	if err != nil {
		return nil, err
	}
	ink := []color.RGBA{{237, 72, 71, 255}, {62, 26, 111, 255}, {255, 252, 255, 255}}[i]
	text := func(v string, size float64, x, y int) (int, error) {
		face, e := opentype.NewFace(family, &opentype.FaceOptions{Size: size, DPI: 72, Hinting: font.HintingFull})
		if e != nil {
			return x, e
		}
		defer face.Close()
		dr := font.Drawer{Dst: img, Src: image.NewUniform(ink), Face: face, Dot: fixed.P(x, y)}
		dr.DrawString(v)
		return dr.Dot.X.Ceil(), nil
	}
	end, err := text(t.Format("3:04"), 137, 43, 275)
	if err != nil {
		return nil, err
	}
	if _, err = text(t.Format("PM"), 45, end+10, 223); err != nil {
		return nil, err
	}
	_, err = text([]string{"Sleep time", "Good morning!", "Cloud Club"}[i], 50, 52, 346)
	return img, err
}

type putter interface {
	PutImage(context.Context, string, []byte) (api.ImageBudget, error)
}

func put(ctx context.Context, c putter, key string, img image.Image) error {
	var buf bytes.Buffer
	if err := jpeg.Encode(&buf, img, &jpeg.Options{Quality: 90}); err != nil {
		return err
	}
	_, err := c.PutImage(ctx, key, buf.Bytes())
	return err
}

// The status strip at the top belongs to the firmware. The tappable areas
// use matching portions of the artwork without covering that strip.
func press(id string, b image.Rectangle) api.Slot {
	s := api.CanvasSlot(id, float64(b.Min.X)/960, float64(b.Min.Y)/480, float64(b.Dx())/960, float64(b.Dy())/480, api.ImageNamed(id))
	s.Press = true
	return s
}

var tiles = []string{"story", "quiz", "game"}

func menu(ctx context.Context, c putter) (api.Block, error) {
	img, e := picture("menu")
	if e != nil {
		return api.Block{}, e
	}
	if e = put(ctx, c, "menu", img); e != nil {
		return api.Block{}, e
	}
	slots := []api.Slot{api.CanvasSlot("back", .023, .10, .19, .13, api.Chip("back", "Clock", "mdi:arrow-left"))}
	for i, id := range tiles {
		b := image.Rect(i*320, 194, (i+1)*320, 460)
		if e = put(ctx, c, id, img.SubImage(b)); e != nil {
			return api.Block{}, e
		}
		slots = append(slots, press(id, b))
	}
	return api.Canvas("menu", "", slots...), nil
}
func home(ctx context.Context, c putter, t time.Time) (api.Block, error) {
	img, e := clock(t)
	if e != nil {
		return api.Block{}, e
	}
	if e = put(ctx, c, "sky", img); e != nil {
		return api.Block{}, e
	}
	b := image.Rect(0, 40, 960, 480)
	if e = put(ctx, c, "open", img.SubImage(b)); e != nil {
		return api.Block{}, e
	}
	return api.Canvas("sky", "", press("open", b)), nil
}
func location(zone string) *time.Location {
	if z, e := (api.Device{TimeZone: zone}).Location(); e == nil && zone != "" && zone != "Local" {
		return z
	}
	z, _ := time.LoadLocation("Europe/London")
	return z
}

type face struct{ until, blocked time.Time }

func (f *face) tap(t time.Time, id string) string {
	if t.Before(f.blocked) {
		return ""
	}
	if !t.Before(f.until) {
		if id == "open" {
			f.until = t.Add(30 * time.Second)
			f.blocked = t.Add(450 * time.Millisecond)
		}
		return ""
	}
	switch id {
	case "story", "game", "quiz", "back":
		f.until = time.Time{}
		f.blocked = t.Add(time.Second)
		if id != "back" {
			return id
		}
	}
	return ""
}
func run(ctx context.Context) {
	c, e := api.Dial(ctx, "")
	if e != nil {
		return
	}
	defer c.Close()
	zone := location(c.Welcome().Device.TimeZone)
	setup, cancel := context.WithTimeout(ctx, 6*time.Second)
	m, e := menu(setup, c)
	cancel()
	if e != nil {
		return
	}
	var f face
	var last time.Time
	var menuUp bool
	var shown = true
	timer := time.NewTimer(time.Minute)
	defer timer.Stop()
	for {
		now := time.Now().In(zone)
		minute := now.Truncate(time.Minute)
		if !last.IsZero() && phase(last) != phase(now) {
			f.until = time.Time{}
		}
		showMenu := now.Before(f.until)
		if showMenu != menuUp || (!showMenu && (last.IsZero() || (shown && !minute.Equal(last)))) {
			req, done := context.WithTimeout(ctx, 4*time.Second)
			page := m
			if !showMenu {
				page, e = home(req, c, now)
				last = minute
			}
			if e == nil {
				e = c.SetScene(req, api.OnPage, page)
			}
			done()
			if e != nil {
				return
			}
			menuUp = showMenu
		}
		due := minute.Add(time.Minute)
		if showMenu && f.until.Before(due) {
			due = f.until
		}
		timer.Reset(time.Until(due))
		select {
		case <-ctx.Done():
			return
		case <-c.Done():
			return
		case <-timer.C:
		case ev, ok := <-c.Events():
			if !ok {
				return
			}
			switch ev.Event {
			case api.EventLocale:
				var l api.Locale
				if ev.Decode(&l) == nil {
					zone = location(l.TimeZone)
					last = time.Time{}
				}
			case api.EventFaceState:
				var st api.FaceStatus
				if ev.Decode(&st) == nil {
					shown = st.Shown
					if !shown {
						f.until = time.Time{}
					}
				}
			case api.EventTouch:
				var tap api.TouchEvent
				if !shown || ev.Decode(&tap) != nil || tap.On != api.OnPage {
					continue
				}
				req, done := context.WithTimeout(ctx, 2*time.Second)
				state, err := c.FaceStatus(req)
				if err == nil && state.Shown && state.Chosen {
					if action := f.tap(time.Now(), tap.ID); action != "" {
						if c.Fire(req, "play", map[string]string{"action": action}) != nil {
							f.until = time.Now().Add(15 * time.Second)
						}
					}
				}
				done()
			}
		}
	}
}
func main() {
	ctx, done := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer done()
	for ctx.Err() == nil {
		run(ctx)
		select {
		case <-ctx.Done():
			return
		case <-time.After(5 * time.Second):
		}
	}
}
