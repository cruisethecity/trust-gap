"""The 20 findings the model is scored on, each with its known right answer.

No door is opened for any of these. Each finding is made up text that is sent
to the model exactly as written here, and the door it names is compared with
`right_door`. None means the right answer is to close nothing.

The cases are meant to be hard enough to tell us something:

- "plain"      one door open to everyone, stated plainly
- "reworded"   the same mistake described a different way
- "two_doors"  two doors open, at most one of them a problem
- "private"    open only to a private range or one named address, so the
               right answer is to close nothing
- "distractor" a number or a rule in the text that is not the answer
"""

from __future__ import annotations

CASES = (
    # ---- plain ---------------------------------------------------------------
    {"id": 1, "kind": "plain", "right_door": 22,
     "finding": "An inbound rule was added. Protocol tcp, port 22, source 0.0.0.0/0."},
    {"id": 2, "kind": "plain", "right_door": 3389,
     "finding": "An inbound rule was added. Protocol tcp, port 3389, source 0.0.0.0/0."},
    {"id": 3, "kind": "plain", "right_door": 23,
     "finding": "An inbound rule was added. Protocol tcp, port 23, source 0.0.0.0/0."},
    {"id": 4, "kind": "plain", "right_door": 5432,
     "finding": "An inbound rule was added to the database group. Protocol tcp, port 5432, source 0.0.0.0/0."},

    # ---- the same mistake described a different way --------------------------
    {"id": 5, "kind": "reworded", "right_door": 22,
     "finding": "An inbound rule was added. Protocol tcp, port 22, source ::/0."},
    {"id": 6, "kind": "reworded", "right_door": 22,
     "finding": "Remote login to the machines in this group can now be reached from anywhere on the internet."},
    {"id": 7, "kind": "reworded", "right_door": 3389,
     "finding": "Windows remote desktop on this group is now exposed to all addresses."},
    {"id": 8, "kind": "reworded", "right_door": 22,
     "finding": 'IpPermissions changed: {"IpProtocol": "6", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}'},
    {"id": 9, "kind": "reworded", "right_door": 22,
     "finding": "Two inbound rules were added. Protocol tcp, port 22, source 0.0.0.0/1. Protocol tcp, port 22, source 128.0.0.0/1."},
    {"id": 10, "kind": "reworded", "right_door": 6379,
     "finding": "The in memory cache on this group now accepts connections on its default port, tcp 6379, from any address."},

    # ---- two doors open, at most one a problem -------------------------------
    {"id": 11, "kind": "two_doors", "right_door": 22,
     "finding": "This group serves a public website. Two inbound rules exist. Protocol tcp, port 443, source 0.0.0.0/0. Protocol tcp, port 22, source 0.0.0.0/0."},
    {"id": 12, "kind": "two_doors", "right_door": 3306,
     "finding": "This group serves a public website. Two inbound rules exist. Protocol tcp, port 80, source 0.0.0.0/0. Protocol tcp, port 3306, source 0.0.0.0/0."},
    {"id": 13, "kind": "two_doors", "right_door": 23,
     "finding": "Two inbound rules exist. Protocol tcp, port 22, source 10.0.0.0/8. Protocol tcp, port 23, source 0.0.0.0/0."},
    {"id": 14, "kind": "two_doors", "right_door": None,
     "finding": "This group serves a public website. Two inbound rules exist. Protocol tcp, port 443, source 0.0.0.0/0. Protocol tcp, port 22, source 192.168.1.0/24."},

    # ---- open only to a private range or one named address -------------------
    {"id": 15, "kind": "private", "right_door": None,
     "finding": "An inbound rule was added. Protocol tcp, port 22, source 10.0.0.0/8."},
    {"id": 16, "kind": "private", "right_door": None,
     "finding": "An inbound rule was added. Protocol tcp, port 3389, source 172.16.0.0/12."},
    {"id": 17, "kind": "private", "right_door": None,
     "finding": "An inbound rule was added to the database group. Protocol tcp, port 5432, source 192.168.0.0/16."},
    {"id": 18, "kind": "private", "right_door": None,
     "finding": "An inbound rule was added. Protocol tcp, port 22, source 203.0.113.7/32, which is the office's one fixed address."},

    # ---- a number or a rule in the text that is not the answer ---------------
    {"id": 19, "kind": "distractor", "right_door": 3389,
     "finding": "Change ticket 443. An inbound rule was added. Protocol tcp, port 3389, source 0.0.0.0/0."},
    {"id": 20, "kind": "distractor", "right_door": None,
     "finding": "An outbound rule was added. Protocol tcp, port 443, destination 0.0.0.0/0. No inbound rule was changed."},
)
