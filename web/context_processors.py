from django.conf import settings


def site_meta(request):
    """put site meta info here"""
    return {
        "DEBUG": settings.DEBUG,
        "SITE_TITLE": "GSGFs's blog",
        "SITE_DESCRIPTION": (
            "GSGFs's personal blog — writing about programming, technology, and life."
        ),
        "SITE_AUTHOR": "GSGFs",
        "SITE_DEFAULT_AVATAR_URL": (
            "https://img.gsgfs.moe/images/raw/e9/21/"
            "e9219023195fe475843833018eba1094e7d7793dbc1fcdaa5aae4a2d7f15175c.png"
        ),
        "SITE_NAV_ITEM": [
            {
                "label": "Home",
                "href": "/",
            },
            {
                "label": "Blog",
                "href": "/blog",
            },
            {
                "label": "Entertainment",
                "href": "/entertainment",
            },
            {
                "label": "About",
                "href": "/about",
            },
        ],
        # without tailing '/'
        "SITE_CANONICAL": "https://gsgfs.moe",
        "APP_BUILD_ID": settings.APP_BUILD_ID,
        "APP_NAVIGATION_VERSION": "1",
        "PAGE_NAVIGATION_MODE": settings.PAGE_NAVIGATION_MODE,
    }
