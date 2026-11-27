"""Small shared GTK widgets for the workspace and script editor."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, Pango


def box(vertical=False, spacing=0, css=None):
    widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                     spacing=spacing)
    if css:
        widget.add_css_class(css)
    return widget


def label(text, css=None, *, wrap=False):
    widget = Gtk.Label(label=text, xalign=0, wrap=wrap)
    if wrap:
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if css:
        widget.add_css_class(css)
    return widget


def icon(name, css=None, size=16):
    widget = Gtk.Image.new_from_icon_name(name)
    widget.set_pixel_size(size)
    if css:
        widget.add_css_class(css)
    return widget


def button(text, clicked, *, icon_name=None, css=None):
    if icon_name:
        widget = Gtk.Button.new_from_icon_name(icon_name)
        widget.set_tooltip_text(text)
        widget.update_property([Gtk.AccessibleProperty.LABEL], [text])
    else:
        widget = Gtk.Button(label=text)
    widget.set_valign(Gtk.Align.CENTER)
    if css:
        widget.add_css_class(css)
    widget.connect("clicked", clicked)
    return widget


def margin(widget, all_sides):
    widget.set_margin_start(all_sides)
    widget.set_margin_end(all_sides)
    widget.set_margin_top(all_sides)
    widget.set_margin_bottom(all_sides)
    return widget


def scrolled(child, *, height=-1):
    widget = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=height)
    widget.set_child(child)
    return widget


def row(title, subtitle="", *, icon_name=None):
    widget = Adw.ActionRow(use_markup=False, subtitle_lines=2)
    widget.set_title(title)
    widget.set_subtitle(subtitle)
    if icon_name:
        widget.add_prefix(icon(icon_name))
    return widget
