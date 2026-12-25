package nl.buddyplan.display.data.api

import nl.buddyplan.display.data.DashboardData
import nl.buddyplan.display.data.PersonCalendar
import nl.buddyplan.display.data.WeekDay
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query

interface BuddyplanApi {

    @GET("api/dashboard/etag")
    suspend fun getEtag(@Query("_") cacheBust: Long): EtagResponse

    @GET("api/dashboard")
    suspend fun getDashboardRange(
        @Query("start_date") startDate: String,
        @Query("end_date") endDate: String,
        @Query("_") cacheBust: Long,
    ): DashboardRangeResponse

    @GET("api/mobile/tasks")
    suspend fun getTasks(
        @Query("start") start: String,
        @Query("end") end: String,
        @Query("_") cacheBust: Long,
    ): List<MobileTaskDto>

    @POST("api/tasks/{id}/complete")
    suspend fun completeTask(@Path("id") taskId: String): Response<CompleteTaskResponse>

    @POST("api/auth/login")
    suspend fun login(@Body body: Map<String, String>): LoginResponse

    @GET("api/app/users")
    suspend fun getAppUsers(): List<AppUserDto>

    /** REQ-BE-187: what each person is to do now. */
    @GET("api/guidance")
    suspend fun getGuidance(@Query("_") cacheBust: Long): nl.buddyplan.display.guidance.GuidanceDto

    @POST("api/guidance/{task}/{action}")
    suspend fun guidanceAction(
        @Path("task") taskId: Int,
        @Path("action") action: String,
        @Query("date") date: String?,
    ): nl.buddyplan.display.guidance.ActionResultDto

    @GET
    @retrofit2.http.Streaming
    suspend fun download(@retrofit2.http.Url path: String): okhttp3.ResponseBody

    /** The release the server runs (REQ-BE-076); null for a development server. */
    @GET("api/app/version")
    suspend fun getAppVersion(): AppVersionResponse

    data class AppVersionResponse(val version: String?)

    data class EtagResponse(val etag: String)

    data class AppUserDto(val id: Int, val name: String, val profile_color: String? = null)

    data class LoginResponse(val token: String, val person_id: Int, val name: String)

    data class MobileTaskDto(
        val id: String,
        val title: String,
        val description: String?,
        val icon: String?,
        val person_id: Int?,
        val profile_color: String? = null,
        val date: String,
        val completed: Boolean,
        val waiting_for_approval: Boolean = false,
        val needs_approval: Boolean = false,
    )

    /** REQ-BE-035: 'done', or 'waiting' when the task waits for approval. */
    data class CompleteTaskResponse(
        val ok: Boolean = true,
        val status: String? = null,
    )

    data class DashboardRangeResponse(
        val weeks: List<DashboardWeekDto>? = null,
        val weekDays: List<WeekDay>? = null,
        val calendar: List<PersonCalendar>? = null,
    )

    data class DashboardWeekDto(
        val week_start: String,
        val weekDays: List<WeekDay>,
        val calendar: List<PersonCalendar>,
    )
}
