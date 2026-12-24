A browser’s zoom shortcut takes a fraction of a second to use with a keyboard. What would it take to offer the same control to someone who cannot easily use a keyboard or mouse?

For my bachelor’s project, I built a Python application that detected and tracked eyes in live video. I used OpenCV’s Haar cascade classifiers for detection and connected the tracking system to browser zoom controls.

## When does a movement become a command?

The part I would investigate next is how to distinguish an intentional command from ordinary reading. A reader might pause to study a diagram or move closer to inspect a small label. An unwanted zoom at that moment could make the page harder to navigate.

I would evaluate the interface by asking users to read a passage, enlarge a figure and return to the original view. I would record unintended activations as well as successful commands, then ask users how easy it was to recover from mistakes.

That evaluation is a proposal for future work. The original project implemented live tracking and hands-free zoom.
