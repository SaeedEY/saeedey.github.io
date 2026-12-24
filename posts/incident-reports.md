An incident can end with a service back online and a developer still wondering what went wrong. During my time in IT support, I introduced a workflow for recording bugs in the DevOps backlog. The aim was to keep useful evidence available after the immediate problem had passed.

## Following a request

My troubleshooting work involved API gateway logs, Nginx reverse proxies and uWSGI applications. A useful starting point is to ask how far a request travelled. An error at the gateway tells me what the client saw. The application log may tell a different part of the story.

## What I would put in a ticket

- The operation that failed and the expected result.
- The time window, including the time zone.
- Which components recorded the request and what each reported.
- Any recovery action and what changed afterwards.
- What is still unknown.

I would keep observations separate from possible causes. “The request timed out” gives the next engineer a specific event to investigate. “The database is slow” needs evidence of its own.
