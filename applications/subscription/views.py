from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import render, redirect
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required

from .models import Transaction, Subscription
from applications.accounts.models import Madrasa

SUBSCRIPTION_FEE = 299.00  # INR


@login_required
def subscribe_view(request):
    from applications.subscription.models import SubscriptionSettings
    if not SubscriptionSettings.is_enabled():
        return redirect("home")

    return render(request, "subscription/subscription.html", {"amount": SUBSCRIPTION_FEE})


@login_required
def create_order(request):
    """Offline placeholder: external payment gateway calls are disabled."""
    if request.method != "POST":
        return HttpResponseBadRequest("Invalid method")
    return HttpResponse(
        "Online payment gateway integration is disabled in offline mode.",
        status=503,
    )


@csrf_exempt
def webhook_listener(request):
    """Offline placeholder for legacy webhook route."""
    return HttpResponse("Offline mode: external payment webhooks disabled.", status=503)


def payment_success(request):
    order_id = request.GET.get("order_id")
    tx = None
    if order_id:
        tx = Transaction.objects.filter(order_id=order_id).first()
        if tx:
            madrasa = Madrasa.objects.filter(id=tx.institution.id).last()
            if madrasa:
                user = madrasa.user
                if user:
                    user.subscribed = True
                    user.save()
    return render(request, "subscription/success.html", {"tx": tx})

