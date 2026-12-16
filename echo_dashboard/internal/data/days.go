package data

// Days puts n days from start in one Dashboard, as a calendar with n day columns: day i of the result
// is start plus i days, taken from the week it falls in (REQ-ECH-007). week gives a cached week by its
// Monday, false when it is not cached. A day whose week is missing is left out; false when none is
// found. The tasks are today's, from the first week found.
func Days(start string, n int, week func(monday string) (Dashboard, bool)) (Dashboard, bool) {
	var out Dashboard
	rows := map[string]int{}
	weeks := map[string]Dashboard{}
	found := false
	for i := range n {
		date := AddDays(start, i)
		monday := MondayOf(date)
		w, ok := weeks[monday]
		if !ok {
			if w, ok = week(monday); !ok {
				continue
			}
			weeks[monday] = w
		}
		idx := WeekdayIndex(date)
		if idx >= len(w.WeekDays) || w.WeekDays[idx].ISO != date {
			continue // not the week asked for
		}
		if !found {
			out.Todo, found = w.Todo, true
		}
		col := len(out.WeekDays)
		out.WeekDays = append(out.WeekDays, w.WeekDays[idx])
		for _, p := range w.Calendar {
			r, ok := rows[p.Name]
			if !ok {
				r = len(out.Calendar)
				rows[p.Name] = r
				out.Calendar = append(out.Calendar, PersonCalendar{Name: p.Name})
			}
			out.Calendar[r].setDay(col, p.EventsForDay(idx))
		}
	}
	return out, found
}

// WeekdayIndex is 0 for a Monday to 6 for a Sunday.
func WeekdayIndex(isoDate string) int {
	return int(parse(isoDate).Sub(parse(MondayOf(isoDate))).Hours() / 24)
}

// setDay sets the items of day 0 (Monday) .. 6, the opposite of EventsForDay.
func (p *PersonCalendar) setDay(i int, items []CalendarItem) {
	switch i {
	case 0:
		p.Monday = items
	case 1:
		p.Tuesday = items
	case 2:
		p.Wednesday = items
	case 3:
		p.Thursday = items
	case 4:
		p.Friday = items
	case 5:
		p.Saturday = items
	case 6:
		p.Sunday = items
	}
}
