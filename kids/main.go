// Command mira-kids draws the current activity. Home Assistant owns the dialogue.
// One event loop preserves command, tap and physical release ordering.
package main

import (
	"context"
	"crypto/ed25519"
	"encoding/hex"
	"errors"
	"os"
	"os/signal"
	"regexp"
	"strings"
	"syscall"
	"time"

	api "github.com/HuskerMinion/techo5/echod/pkg/addonapi"
)

const idleTimeout = 3 * time.Minute

var turnID = regexp.MustCompile("^[a-f0-9]{32}$")

type device interface {
	SetScene(context.Context, string, api.Block) error
	HoldScreen(context.Context) error
	CloseScreen(context.Context) error
	HoldAwake(context.Context, time.Duration) (api.Awake, error)
	RenewAwake(context.Context, string, time.Duration) (api.Awake, error)
	ReleaseAwake(context.Context, string) error
	Fire(context.Context, string, map[string]string) error
	Speak(context.Context, string) (int, error)
	CancelSpeech(context.Context) (int, error)
}

type display struct {
	key            ed25519.PublicKey
	challenge      string
	validUntil     time.Time
	d              device
	current        page
	turn, awake    string
	expires, retry <-chan time.Time
	shown          bool
}

func (s *display) close(ctx context.Context) error {
	s.turn, s.current, s.shown = "", page{}, false
	s.expires, s.retry = nil, nil
	s.challenge = ""
	err := s.d.CloseScreen(ctx)
	if s.awake != "" {
		err = errors.Join(err, s.d.ReleaseAwake(ctx, s.awake))
		s.awake = ""
	}
	_, cancelErr := s.d.CancelSpeech(ctx)
	return errors.Join(err, cancelErr, s.d.SetScene(ctx, api.OnPage, idle()))
}

func (s *display) show(ctx context.Context, turn string, p page, say string) error {
	if err := s.d.SetScene(ctx, api.OnPage, p.scene(turn)); err != nil {
		return err
	}
	if s.awake == "" {
		a, err := s.d.HoldAwake(ctx, idleTimeout)
		if err != nil {
			return err
		}
		s.awake = a.Handle
		if err := s.d.HoldScreen(ctx); err != nil {
			return err
		}
	} else if _, err := s.d.RenewAwake(ctx, s.awake, idleTimeout); err != nil {
		return err
	}
	s.turn, s.current = turn, p
	s.expires, s.retry = time.After(idleTimeout), nil
	if _, err := s.d.CancelSpeech(ctx); err != nil {
		return err
	}
	if say != "" {
		if _, err := s.d.Speak(ctx, say); err != nil {
			return err
		}
	}
	return nil
}

func (s *display) command(ctx context.Context, c api.CommandEvent) (string, bool, error) {
	get := func(key string) string { v, _ := c.Args[key].(string); return v }
	turn := get("turn")
	if c.Command == "status" && get("check") == "v1" {
		return s.status(), true, nil
	}
	if !s.authorize(c) {
		return "not paired", false, nil
	}
	if !turnID.MatchString(turn) && !(c.Command == "finish" && turn == "active") {
		return "invalid", false, nil
	}
	switch c.Command {
	case "finish":
		if s.turn != "" && s.turn != turn && turn != "active" {
			return "stale", false, nil
		}
		if s.turn != "" {
			if err := s.close(ctx); err != nil {
				return "close failed", false, err
			}
		}
	case "show":
		if s.turn != get("previous") || s.turn == turn {
			return "stale", false, nil
		}
		p, err := readPage(get("page"))
		say := get("say")
		if err != nil || say != "" && !plain(say, 400) {
			return "invalid", false, nil
		}
		if err := s.show(ctx, turn, p, say); err != nil {
			return "screen unavailable", false, s.close(ctx)
		}
	default:
		return "invalid", false, nil
	}
	return "ok", true, nil
}

// A lost HA connection must never trap someone in a held page. The local
// stop and expiry release it before trying to tell Home Assistant.
func (s *display) leave(ctx context.Context, reason string) error {
	if s.turn == "" {
		return nil
	}
	turn := s.turn
	err := s.close(ctx)
	_ = s.d.Fire(ctx, "tap", map[string]string{"turn": turn, "action": reason})
	return err
}

func (s *display) touch(ctx context.Context, t api.TouchEvent) error {
	if s.turn == "" || t.On != api.OnPage {
		return nil
	}
	id, ok := strings.CutSuffix(t.ID, "_"+s.turn[:12])
	if !ok || !s.current.allows(id) {
		return nil
	}
	if id == "stop" {
		return s.leave(ctx, "stop")
	}
	if s.retry == nil {
		// The firmware counts even failed notifications against its event budget.
		// Stop always bypasses this gate and releases the local page first.
		s.retry = time.After(5 * time.Second)
		_ = s.d.Fire(ctx, "tap", map[string]string{"turn": s.turn, "action": id})
	}
	return nil
}

func (s *display) state(ctx context.Context, e api.ScreenStateEvent) error {
	if e.On != api.OnPage || s.turn == "" {
		return nil
	}
	if !e.Held {
		return s.leave(ctx, "release")
	}
	s.shown = e.Shown // A voice overlay or alarm can temporarily cover the page.
	return nil
}

func run(ctx context.Context) {
	c, err := api.Dial(ctx, "")
	if err != nil {
		return
	}
	defer c.Close() // The daemon drops holds on disconnect, including failed cleanup.
	key, err := hex.DecodeString(publicHex)
	if err != nil || len(key) != ed25519.PublicKeySize {
		return
	}
	s := display{d: c, key: key}
	setup, cancel := context.WithTimeout(ctx, 3*time.Second)
	err = c.SetScene(setup, api.OnPage, idle())
	cancel()
	if err != nil {
		return
	}
	for {
		select {
		case <-ctx.Done():
			return
		case <-c.Done():
			return
		case <-s.retry:
			s.retry = nil
		case <-s.expires:
			req, done := context.WithTimeout(ctx, 3*time.Second)
			err = s.leave(req, "timeout")
			done()
		case ev, ok := <-c.Events():
			if !ok {
				return
			}
			req, done := context.WithTimeout(ctx, 3*time.Second)
			switch ev.Event {
			case api.EventCommand:
				var cmd api.CommandEvent
				if ev.Decode(&cmd) == nil && cmd.Call != 0 {
					text, success, fatal := s.command(req, cmd)
					err = errors.Join(fatal, c.ReplyCommand(req, cmd.Call, success, text))
				}
			case api.EventTouch:
				var t api.TouchEvent
				if ev.Decode(&t) == nil {
					err = s.touch(req, t)
				}
			case api.EventScreenState:
				var state api.ScreenStateEvent
				if ev.Decode(&state) == nil {
					err = s.state(req, state)
				}
			}
			done()
		}
		if err != nil {
			return
		}
	}
}

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer cancel()
	for ctx.Err() == nil {
		run(ctx)
		select {
		case <-ctx.Done():
			return
		case <-time.After(3 * time.Second):
		}
	}
}
