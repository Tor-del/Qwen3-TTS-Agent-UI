import tkinter as tk


def enable_clipboard(widget):
    multiline = isinstance(widget, tk.Text)

    def selection():
        if multiline:
            ranges = widget.tag_ranges('sel')
            return (ranges[0], ranges[-1]) if ranges else None
        if widget.selection_present():
            return widget.index('sel.first'), widget.index('sel.last')
        return None

    def editable():
        if multiline:
            return widget.cget('state') == 'normal'
        return not any(widget.instate((state,)) for state in ('disabled', 'readonly'))

    def perform(action):
        bounds = selection()
        if action in ('cut', 'copy'):
            if bounds and (action == 'copy' or editable()):
                start, end = bounds
                value = (widget.get(start, end) if multiline else
                         widget.tk.call('string', 'range', widget.get(), start, end - 1))
                widget.clipboard_clear()
                widget.clipboard_append(value)
                if action == 'cut':
                    widget.delete(start, end)
        elif action == 'paste' and editable():
            try:
                value = widget.clipboard_get()
            except tk.TclError:
                return 'break'
            if bounds:
                if multiline:
                    widget.mark_set('insert', bounds[0])
                else:
                    widget.icursor(bounds[0])
                widget.delete(*bounds)
            widget.insert('insert', value if multiline else ' '.join(value.splitlines()))
        elif action == 'all':
            if multiline:
                widget.tag_add('sel', '1.0', 'end-1c')
            else:
                widget.selection_range(0, 'end')
        return 'break'

    actions = {'a': 'all', 'c': 'copy', 'v': 'paste', 'x': 'cut'}
    win32 = widget.tk.call('tk', 'windowingsystem') == 'win32'

    def control_key(event):
        # Windows reports the physical A/C/V/X virtual key even with a non-Latin layout.
        key = chr(event.keycode).lower() if win32 and 65 <= event.keycode <= 90 else event.keysym.lower()
        if key in actions:
            return perform(actions[key])
        return None

    widget.bind('<Control-KeyPress>', control_key)
    for action in ('cut', 'copy', 'paste'):
        widget.bind(f'<<{action.title()}>>', lambda _event, action=action: perform(action))

    menu = tk.Menu(widget, tearoff=False)
    for action, label in (('cut', 'Cut'), ('copy', 'Copy'), ('paste', 'Paste'), ('all', 'Select all')):
        menu.add_command(label=label, command=lambda action=action: perform(action))

    def popup(event):
        widget.focus_set()
        selected = selection() is not None
        for index, available in enumerate((selected and editable(), selected, editable())):
            menu.entryconfigure(index, state='normal' if available else 'disabled')
        menu.tk_popup(event.x_root, event.y_root)
        return 'break'

    widget.bind('<Button-3>', popup)
    return widget
