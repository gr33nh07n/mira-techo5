package main

import (
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"strings"
	"testing"
	"time"

	api "github.com/HuskerMinion/techo5/echod/pkg/addonapi"
)

type fake struct {
	holds, renews, releases, closes, says int
	fail                                  string
	taps                                  []string
}

func (f *fake) err(what string) error {
	if f.fail == what {
		return errors.New("synthetic failure")
	}
	return nil
}
func (f *fake) SetScene(_ context.Context, on string, p api.Block) error {
	if e := api.ValidScene(on, p, nil); e != nil {
		return e
	}
	return f.err("scene")
}
func (f *fake) HoldScreen(context.Context) error  { f.holds++; return f.err("hold") }
func (f *fake) CloseScreen(context.Context) error { f.closes++; return f.err("close") }
func (f *fake) HoldAwake(context.Context, time.Duration) (api.Awake, error) {
	return api.Awake{Handle: "demo"}, f.err("awake")
}
func (f *fake) RenewAwake(context.Context, string, time.Duration) (api.Awake, error) {
	f.renews++
	return api.Awake{Handle: "demo"}, f.err("renew")
}
func (f *fake) ReleaseAwake(context.Context, string) error { f.releases++; return f.err("release") }
func (f *fake) Fire(_ context.Context, name string, args map[string]string) error {
	if name != "tap" || !turnID.MatchString(args["turn"]) {
		return errors.New("bad event")
	}
	f.taps = append(f.taps, args["action"])
	return f.err("event")
}
func (f *fake) Speak(context.Context, string) (int, error) { f.says++; return 1, f.err("say") }
func (f *fake) CancelSpeech(context.Context) (int, error)  { return 0, f.err("cancel") }

const first = "11111111111111111111111111111111"
const next = "22222222222222222222222222222222"
const valid = `{"title":"Quick quiz","detail":"One of five","body":"Which colour?","nav":["skip","repeat"],"choices":["Pink","Blue","Gold"]}`

func show(turn, previous, say string) api.CommandEvent {
	return api.CommandEvent{Call: 1, Command: "show", Args: map[string]any{"turn": turn, "previous": previous, "page": valid, "say": say}}
}

var public, private, _ = ed25519.GenerateKey(rand.Reader)

func sign(s *display, c api.CommandEvent) api.CommandEvent {
	s.key = public
	s.status()
	c.Args["signature"] = hex.EncodeToString(ed25519.Sign(private, signedBytes(s.challenge, c)))
	return c
}
func send(t *testing.T, s *display, c api.CommandEvent, want bool) {
	t.Helper()
	msg, ok, err := s.command(t.Context(), sign(s, c))
	if err != nil || ok != want {
		t.Fatalf("%v %s %v", ok, msg, err)
	}
}
func tap(t *testing.T, s *display, name, turn string) {
	t.Helper()
	if err := s.touch(t.Context(), api.TouchEvent{On: api.OnPage, ID: name + "_" + turn[:12]}); err != nil {
		t.Fatal(err)
	}
}
func TestLifecycle(t *testing.T) {
	f := new(fake)
	s := display{d: f}
	send(t, &s, show(first, "", ""), true)
	tap(t, &s, "pick1", first)
	tap(t, &s, "pick2", first)
	send(t, &s, show(first, "", ""), false)
	if f.says != 0 || len(f.taps) != 1 || f.taps[0] != "pick1" {
		t.Fatal("duplicate tap or speech")
	}
	send(t, &s, show(next, first, "Blue"), true)
	tap(t, &s, "pick2", first)
	tap(t, &s, "clue", next)
	if f.holds != 1 || f.renews != 1 || f.says != 1 || len(f.taps) != 1 {
		t.Fatal("repeated hold or stale tap")
	}
	_ = s.state(t.Context(), api.ScreenStateEvent{On: api.OnPage, Held: true, Shown: false})
	if s.turn != next {
		t.Fatal("temporary overlay closed the activity")
	}
	send(t, &s, api.CommandEvent{Command: "finish", Args: map[string]any{"turn": first}}, false)
	_ = s.state(t.Context(), api.ScreenStateEvent{On: api.OnPage})
	if s.turn != "" || s.awake != "" || s.expires != nil || f.releases != 1 || f.taps[1] != "release" {
		t.Fatal("hardware exit")
	}
	send(t, &s, show(first, next, ""), false)
}
func TestStopOffline(t *testing.T) {
	for _, action := range []string{"stop", "timeout"} {
		f := new(fake)
		s := display{d: f}
		send(t, &s, show(first, "", ""), true)
		tap(t, &s, "skip", first)
		f.fail = "event"
		if action == "stop" {
			tap(t, &s, "stop", first)
		} else if s.leave(t.Context(), action) != nil {
			t.Fatal("expired")
		}
		if s.turn != "" || s.expires != nil || f.closes != 1 || f.releases != 1 {
			t.Fatal(action)
		}
	}
}
func TestInvalid(t *testing.T) {
	f := new(fake)
	s := display{d: f}
	for _, p := range []string{"", "{}", strings.Repeat("x", 1025), strings.Replace(valid, "skip", "command", 1), strings.Replace(valid, "Pink", "", 1), strings.Replace(valid, "repeat", "skip", 1)} {
		c := show(first, "", "")
		c.Args["page"] = p
		send(t, &s, c, false)
	}
	send(t, &s, show("missing", "", ""), false)
	send(t, &s, show(first, "", strings.Repeat("x", 401)), false)
	if f.holds != 0 {
		t.Fatal("held for invalid input")
	}
}
func TestRecovery(t *testing.T) {
	for _, failure := range []string{"hold", "renew", "awake", "say", "release", "close"} {
		f := new(fake)
		s := display{d: f}
		if failure == "renew" || failure == "close" || failure == "release" {
			send(t, &s, show(first, "", ""), true)
		}
		f.fail = failure
		switch failure {
		case "renew":
			send(t, &s, show(next, first, ""), false)
		case "release", "close":
			_, ok, err := s.command(t.Context(), sign(&s, api.CommandEvent{Command: "finish", Args: map[string]any{"turn": first}}))
			if ok || err == nil {
				t.Fatal("failed release must cause disconnect")
			}
		default:
			send(t, &s, show(first, "", "Blue"), false)
		}
		if s.awake != "" || s.turn != "" || f.closes != 1 {
			t.Fatal(failure)
		}
	}
}

func TestTapDuringOutage(t *testing.T) {
	f := new(fake)
	s := display{d: f}
	send(t, &s, show(first, "", ""), true)
	f.fail = "event"
	for range 20 {
		tap(t, &s, "skip", first)
	}
	tap(t, &s, "stop", first)
	if len(f.taps) != 2 || f.taps[0] != "skip" || f.taps[1] != "stop" || f.closes != 1 || s.turn != "" {
		t.Fatalf("offline event attempts %d, local closes %d", len(f.taps), f.closes)
	}
}

func TestOnlyPairedContent(t *testing.T) {
	f := new(fake)
	s := display{d: f, key: public}
	command := show(first, "", "Blue")
	s.status()
	denied := func(c api.CommandEvent) {
		t.Helper()
		if _, ok, _ := s.command(t.Context(), c); ok {
			t.Fatal("unauthorised request")
		}
	}
	denied(command)
	for _, field := range []string{"page", "say", "turn"} {
		attempt := sign(&s, show(first, "", "Blue"))
		attempt.Args[field] = map[string]string{"page": strings.Replace(valid, "Which colour?", "Synthetic unreviewed test", 1), "say": "Synthetic narration", "turn": next}[field]
		denied(attempt)
	}
	expired := sign(&s, command)
	s.validUntil = time.Now().Add(-time.Second)
	denied(expired)
	if f.holds != 0 || f.says != 0 {
		t.Fatal("untrusted command reached the device")
	}
	valid := sign(&s, command)
	if _, ok, _ := s.command(t.Context(), valid); !ok {
		t.Fatal("signed page refused")
	}
	if s.challenge != "" {
		t.Fatal("challenge reused")
	}
	denied(valid)
	send(t, &s, api.CommandEvent{Command: "finish", Args: map[string]any{"turn": "active"}}, true)
	if s.turn != "" {
		t.Fatal("recovery close failed")
	}
}

func TestSpeechCancelFailure(t *testing.T) {
	f := &fake{fail: "cancel"}
	s := display{d: f}
	if s.show(t.Context(), "0123456789abcdef", page{Title: "Test", Body: "Question"}, "hello") == nil || f.says != 0 || s.awake == "" {
		t.Fatal("cancel must prevent replacement")
	}
	if s.close(t.Context()) == nil || s.awake != "" || f.closes != 1 {
		t.Fatal("must release and report cancellation")
	}
}
