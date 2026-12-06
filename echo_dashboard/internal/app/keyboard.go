package app

import "github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"

// TextInput is a field typed with the device's keyboard (REQ-ECH-013).
type TextInput struct {
	Label string // Dutch, shown above the device's keyboard
	Kind  string // text, password, url, number, search or textarea
	Value string
}

// editor follows the device's keyboard for one field: characters and Backspace change a copy, which
// becomes the field's value only when the typing is finished with Enter (then done); done alone, a
// keyboard that closed by itself, or a lost connection leave the field as it was.
type editor struct {
	in     *TextInput
	buf    []rune
	finish bool
}

// begin starts editing in and gives the request for the keyboard. A password starts empty.
func (ed *editor) begin(in *TextInput) host.Field {
	ed.in, ed.finish = in, false
	ed.buf = []rune(in.Value)
	if in.Kind == "password" {
		ed.buf = nil
	}
	return host.Field{Up: true, Kind: in.Kind, Value: string(ed.buf), Label: in.Label}
}

// active is true while the keyboard is up for a field.
func (ed *editor) active() bool { return ed.in != nil }

// key takes a key event; it returns true when the keyboard went away.
func (ed *editor) key(e host.Event) bool {
	if ed.in == nil {
		return false
	}
	switch {
	case e.T == "text":
		ed.buf = append(ed.buf, []rune(e.S)...)
	case e.T == "key" && e.K == "Backspace":
		if len(ed.buf) > 0 {
			ed.buf = ed.buf[:len(ed.buf)-1]
		}
	case e.T == "key" && e.K == "Enter":
		if ed.in.Kind == "textarea" {
			ed.buf = append(ed.buf, '\n')
		} else {
			ed.finish = true
		}
	case e.T == "key" && e.K == "done":
		if ed.finish {
			ed.in.Value = string(ed.buf)
		}
		ed.cancel()
		return true
	}
	return false
}

// cancel forgets the typing.
func (ed *editor) cancel() { ed.in, ed.buf, ed.finish = nil, nil, false }

// hostFieldDown takes the device's keyboard away.
var hostFieldDown = host.Field{Up: false}
