package api

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
)

func client(s *fakeserver.Server, token string) *Client {
	return &Client{
		BaseURL: func() string { return s.URL + "/" }, // a trailing slash as a user might type it
		Token:   func() string { return token },
		HTTP:    NewHTTPClient(),
		Now:     func() time.Time { return time.UnixMilli(42) },
	}
}

func TestLoginAsADashboardDevice(t *testing.T) {
	s := fakeserver.New("tok")
	defer s.Close()
	c := client(s, "")
	l, err := c.Login(context.Background(), "ouder", "geheim", "dev1", "Echo Show 8")
	if err != nil || l.Token != "tok" || l.Name != "Ouder" {
		t.Fatalf("%+v %v", l, err)
	}
	if _, err := c.Login(context.Background(), "ouder", "fout", "dev1", "Echo Show 8"); !errors.Is(err, ErrAuth) {
		t.Errorf("wrong password gave %v", err)
	}
}

func TestEndpointsAndErrors(t *testing.T) {
	s := fakeserver.New("tok")
	defer s.Close()
	ctx := context.Background()
	pid := 3
	s.Tasks = []data.CachedTask{{ID: "7", Title: "Tafel dekken", Date: "2026-11-17", PersonID: &pid}}
	c := client(s, "tok")

	if e, err := c.Etag(ctx); err != nil || e != "e1" {
		t.Errorf("etag %q %v", e, err)
	}
	if s.Queries[len(s.Queries)-1]["_"] != "42" {
		t.Errorf("no cache bust: %v", s.Queries)
	}
	weeks, err := c.DashboardRange(ctx, "2026-11-16", "2026-11-29")
	if err != nil || len(weeks) != 2 || len(weeks["2026-11-23"].WeekDays) != 7 {
		t.Errorf("weeks %v %v", weeks, err)
	}
	tasks, err := c.Tasks(ctx, "2026-11-16", "2026-11-22")
	if err != nil || len(tasks) != 1 || tasks[0].Icon != "default" || *tasks[0].PersonID != 3 {
		t.Errorf("tasks %+v %v", tasks, err)
	}

	s.Complete["7"] = "waiting"
	if st, err := c.CompleteTask(ctx, "7"); err != nil || st != "waiting" {
		t.Errorf("complete %q %v", st, err)
	}
	if _, err := c.CompleteTask(ctx, "8"); !errors.Is(err, ErrForbidden) {
		t.Errorf("forbidden gave %v", err)
	}
	if _, err := client(s, "oud").Etag(ctx); !errors.Is(err, ErrAuth) {
		t.Errorf("bad token gave %v", err)
	}
	s.Status["/api/dashboard/etag"] = 500
	var se *StatusError
	if _, err := c.Etag(ctx); !errors.As(err, &se) || se.Code != 500 {
		t.Errorf("500 gave %v", err)
	}
	if _, err := (&Client{BaseURL: func() string { return " " }}).Etag(ctx); err == nil {
		t.Error("no server address gave no error")
	}
}
