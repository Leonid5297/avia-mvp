from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .serializers import CitySearchParamsSerializer, CitySerializer, DeeplinkParamsSerializer


class CitySearchView(APIView):
    """GET /api/cities/search?q=мос -> {"results": [{name, iata, country_code, lat, lon}, ...]}"""

    def get(self, request):
        params = CitySearchParamsSerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        cities = services.search_cities(params.validated_data["q"])
        return Response({"results": CitySerializer(cities, many=True).data})


class DeeplinkView(APIView):
    """GET /api/deeplink?mode=plane&origin=MOW&destination=LED&date=2026-06-12 -> {"url": "..."}"""

    def get(self, request):
        params = DeeplinkParamsSerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        data = params.validated_data
        url = services.build_deeplink(data["mode"], data["origin"], data["destination"], data["date"])
        return Response({"url": url})
